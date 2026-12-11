"""Entity resolution: merges spelling variants of the same customer / item and records
each merge in the migration X-ray with the reason and the source lines involved."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from ..canonical import CleaningAction, Dataset, Item, Party, Provenance
from .normalize import clean_display_name, name_similarity, normalize_phone, phonetic_key

PARTY_MERGE_THRESHOLD = 0.88
# words that say what kind of business it is, not which one ("Bilal Store" == "Bilal General Store")
GENERIC_PARTY_WORDS = {"store", "stores", "general", "traders", "trader", "trading", "mart", "shop", "sons", "and", "co",
                       "company", "enterprises", "bhai", "bhae", "sb", "sahab", "saab", "haji", "seth", "kiryana", "karyana", "the"}


def party_words(name: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if w not in GENERIC_PARTY_WORDS and len(w) > 1}
ITEM_MERGE_THRESHOLD = 0.86


def item_key(name: str) -> str:
    s = name.lower()
    s = re.sub(r"(\d+)\s*(grams?|grm|gms?|gm|g)\b", r"\1g", s)
    s = re.sub(r"(\d+)\s*(kgs?|kilo)\b", r"\1kg", s)
    s = re.sub(r"(\d+)\s*(ml|ltr|litre|liter|l)\b", lambda m: m.group(1) + ("ml" if m.group(2) == "ml" else "l"), s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = s.replace("ee", "i").replace("oo", "u")
    s = re.sub(r"(.)\1+", r"\1", s)
    return " ".join(s.split())


def item_similarity(a: str, b: str) -> float:
    ka, kb = item_key(a), item_key(b)
    if ka == kb:
        return 1.0
    # sizes must match if both mention one ("Lipton 950g" != "Lipton 475g")
    sa, sb = re.findall(r"\d+(?:g|kg|ml|l)\b", ka), re.findall(r"\d+(?:g|kg|ml|l)\b", kb)
    if sa and sb and sa != sb:
        return 0.0
    return round(SequenceMatcher(None, ka, kb).ratio(), 3)


def _title_item(name: str) -> str:
    out = []
    for w in name.split():
        out.append(w if re.search(r"\d", w) else w.capitalize())
    return " ".join(out)


class Resolver:
    def __init__(self, ds: Dataset):
        self.ds = ds

    # ------------------------------------------------------------ parties
    def party(self, raw_name: str, prov: Provenance, role: str = "customer", phone: str | None = None,
              city: str | None = None) -> Party:
        raw_name = (raw_name or "").strip()
        if not raw_name:
            raw_name = "Unknown Customer"
            self.ds.xray.append(CleaningAction("missing", "(blank name)", raw_name,
                                               "Customer name was empty; parked under a placeholder for review", [prov]))
        norm_phone = normalize_phone(phone)
        if phone and norm_phone and norm_phone != str(phone).strip():
            self.ds.xray.append(CleaningAction("phone", str(phone), norm_phone, "Phone normalised to +92 format", [prov]))
        best, best_score = None, 0.0
        for p in self.ds.parties.values():
            score = max([name_similarity(raw_name, p.name)] + [name_similarity(raw_name, a) for a in p.aliases])
            if norm_phone and p.phone and norm_phone == p.phone:
                score = max(score, 0.99)
            if score > best_score:
                best, best_score = p, score
        if not best or best_score < PARTY_MERGE_THRESHOLD:
            # "Bilal Store" vs "Bilal General Store": same distinctive words, only if exactly ONE party matches
            words = party_words(raw_name)
            cands = [p for p in self.ds.parties.values()
                     if words and any(words <= party_words(n) or party_words(n) <= words for n in [p.name] + p.aliases if party_words(n))]
            if len(cands) == 1:
                best, best_score = cands[0], 0.89
        if best and best_score >= PARTY_MERGE_THRESHOLD:
            if raw_name not in best.aliases and raw_name != best.name:
                best.aliases.append(raw_name)
                why = "same phone number" if (norm_phone and norm_phone == best.phone) else \
                      f"spelling variant (similarity {best_score:.2f}, Roman-Urdu phonetic key '{phonetic_key(raw_name)}')"
                self.ds.xray.append(CleaningAction("merge_party", raw_name, best.name, f"Merged duplicate {role if role == 'supplier' else 'customer'}: {why}",
                                                   [prov] + best.provenance[:1]))
            if role not in best.roles:
                best.roles.append(role)
            best.phone = best.phone or norm_phone
            best.city = best.city or city
            best.provenance.append(prov)
            return best
        display = clean_display_name(raw_name)
        p = Party(name=display, roles=[role], phone=norm_phone, city=city, aliases=[raw_name] if display != raw_name else [],
                  provenance=[prov])
        if display != raw_name:
            self.ds.xray.append(CleaningAction("name", raw_name, display, "Cleaned name (spacing, capitals, honorific like 'bhai/sb' kept as alias)", [prov]))
        if p.id in self.ds.parties:  # identical hash collision of cleaned name
            return self.ds.parties[p.id]
        self.ds.parties[p.id] = p
        return p

    # ------------------------------------------------------------ items
    def item(self, raw_name: str, prov: Provenance, uom: str | None = None, price: float | None = None) -> Item:
        raw_name = (raw_name or "").strip() or "Unknown Item"
        best, best_score = None, 0.0
        for it in self.ds.items.values():
            score = max([item_similarity(raw_name, it.name)] + [item_similarity(raw_name, a) for a in it.aliases])
            if score > best_score:
                best, best_score = it, score
        if not best or best_score < ITEM_MERGE_THRESHOLD:
            # short form ("Lipton", "dalda") that is the brand of exactly ONE known product
            words = set(item_key(raw_name).split())
            cands = [it for it in self.ds.items.values() if words and words <= set(item_key(it.name).split())]
            if len(cands) == 1 and len(words) <= 2:
                best, best_score = cands[0], 0.86
        if best and best_score >= ITEM_MERGE_THRESHOLD:
            if raw_name not in best.aliases and raw_name.lower() != best.name.lower():
                best.aliases.append(raw_name)
                self.ds.xray.append(CleaningAction("merge_item", raw_name, best.name,
                                                   f"Same product written differently (similarity {best_score:.2f})", [prov]))
            if price and not best.sale_price:
                best.sale_price = price
            best.provenance.append(prov)
            return best
        it = Item(name=_title_item(raw_name.strip()), uom=uom or "pcs", sale_price=price, provenance=[prov])
        if it.id in self.ds.items:
            return self.ds.items[it.id]
        self.ds.items[it.id] = it
        return it
