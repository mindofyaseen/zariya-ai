"""Entity resolution: merges spelling variants of the same customer / item and records
each merge in the migration X-ray with the reason and the source lines involved."""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from difflib import SequenceMatcher

from ..canonical import CleaningAction, Dataset, Item, Party, Provenance
from .normalize import clean_display_name, name_similarity, normalize_phone, phonetic_key

PARTY_MERGE_THRESHOLD = 0.88
# words that say what kind of business it is, not which one ("Bilal Store" == "Bilal General Store")
GENERIC_PARTY_WORDS = {"store", "stores", "general", "traders", "trader", "trading", "mart", "shop", "sons", "and", "co",
                       "company", "enterprises", "bhai", "bhae", "sb", "sahab", "saab", "haji", "seth", "kiryana", "karyana", "the",
                       "departmental", "medical", "wholesale", "provision", "cash", "carry", "super", "str", "pharmacy"}


@lru_cache(maxsize=200_000)
def _core(name: str) -> str:
    """The distinctive part of a shop name: 'Bashir Zaidi Departmental Store' -> 'bashir zaidi'."""
    return " ".join(w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if w not in GENERIC_PARTY_WORDS and len(w) > 1)


def party_words(name: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if w not in GENERIC_PARTY_WORDS and len(w) > 1}
ITEM_MERGE_THRESHOLD = 0.86


@lru_cache(maxsize=200_000)
def _first_key(name: str) -> tuple[str, str] | None:
    """Phonetic keys of (given name, family name), when the name has both.
    'Nasir Hamdani' / 'Mansoor Hamdani' and 'Danish Rana' / 'Danish Tareen' are different people."""
    words = [w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if w not in GENERIC_PARTY_WORDS and len(w) > 1]
    return (phonetic_key(words[0]), phonetic_key(words[1])) if len(words) >= 2 else None


# Urdu / everyday names for a product ("cheeni" is sugar, "namak" is salt, "coke" is Coca Cola)
ITEM_SYNONYMS = {"cheeni": "sugar", "chini": "sugar", "namak": "salt", "coke": "coca cola", "doodh": "milk",
                 "chawal": "rice", "sabun": "soap", "tel": "oil", "chai": "tea", "patti": "tea"}
GENERIC_ITEM_WORDS = {"biscuit", "biscuits", "soap", "oil", "ghee", "rice", "milk", "tea", "masala"}


def item_key(name: str) -> str:
    s = name.lower()
    s = re.sub(r"[a-z]+", lambda m: ITEM_SYNONYMS.get(m.group(0), m.group(0)), s)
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


MAX_PROVENANCE = 8  # per party/item: enough to cite, small enough for 5000-client datasets


def _block_keys(name: str) -> set[str]:
    """Blocking keys for a name: phonetic key of each distinctive word (fallback: of every word).
    Two names are only compared if they share a key, so resolution stays ~O(n) at 5000 parties."""
    words = party_words(name) or set(re.findall(r"[a-z0-9]+", (name or "").lower()))
    return {phonetic_key(w) or w for w in words if w}


class Resolver:
    """Entity resolution with blocking (phone, phonetic key per distinctive word) and a cache.

    Rules (each merge is written to the X-ray with its reason):
    1. same phone number -> same party;
    2. different phone numbers -> never merged on name alone (two shops can share a name);
    3. otherwise Roman-Urdu name similarity >= threshold, or the same distinctive words when
       exactly one candidate matches ("Bilal Store" = "Bilal General Store")."""

    @classmethod
    def for_ds(cls, ds: Dataset) -> "Resolver":
        """One shared resolver (and index) per dataset, rebuilt only if parties were added elsewhere."""
        r = ds.__dict__.get("_resolver")
        if r is None or r._n_indexed != len(ds.parties):
            r = cls(ds)
            ds.__dict__["_resolver"] = r
        return r

    def __init__(self, ds: Dataset):
        self.ds = ds
        self._phone: dict[str, str] = {}
        self._blocks: dict[str, set[str]] = {}
        self._cache: dict[tuple[str, str | None], str] = {}
        self._item_cache: dict[str, str] = {}
        for p in ds.parties.values():
            self._index(p)
        self._n_indexed = len(ds.parties)

    def _index(self, p: Party, extra_name: str | None = None) -> None:
        if p.phone:
            self._phone.setdefault(p.phone, p.id)
        for n in ([extra_name] if extra_name else [p.name] + p.aliases):
            for k in _block_keys(n):
                self._blocks.setdefault(k, set()).add(p.id)

    def _candidates(self, raw_name: str) -> list[Party]:
        ids: set[str] = set()
        for k in _block_keys(raw_name):
            ids |= self._blocks.get(k, set())
        return [self.ds.parties[i] for i in ids if i in self.ds.parties]

    @staticmethod
    def _add_prov(obj, prov: Provenance) -> None:
        if len(obj.provenance) < MAX_PROVENANCE:
            obj.provenance.append(prov)

    # ------------------------------------------------------------ parties
    def party(self, raw_name: str, prov: Provenance, role: str = "customer", phone: str | None = None,
              city: str | None = None) -> Party:
        raw_name = (raw_name or "").strip()
        # a saved contact often carries the area in brackets: "Jamil Bhatti (Saddar)"
        raw_name = re.sub(r"\s*\([^)]*\)", "", raw_name).strip() or raw_name
        norm_phone = normalize_phone(phone)
        if not norm_phone and raw_name and normalize_phone(raw_name) and not re.search(r"[a-zA-Z]", raw_name):
            norm_phone, raw_name = normalize_phone(raw_name), ""  # unsaved contact: the "name" is a phone number
        ck = (raw_name.lower(), norm_phone)
        if ck in self._cache and self._cache[ck] in self.ds.parties:
            p = self.ds.parties[self._cache[ck]]
            if role not in p.roles:
                p.roles.append(role)
            p.city = p.city or city
            self._add_prov(p, prov)
            return p
        p = self._party(raw_name, prov, role, phone, norm_phone, city)
        self._cache[ck] = p.id
        return p

    def _party(self, raw_name: str, prov: Provenance, role: str, phone: str | None, norm_phone: str | None,
               city: str | None) -> Party:
        if norm_phone and norm_phone in self._phone:
            best = self.ds.parties[self._phone[norm_phone]]
            return self._merge(best, raw_name or best.name, prov, role, norm_phone, city, 0.99, "same phone number")
        if not raw_name:
            raw_name = f"Customer {norm_phone}" if norm_phone else "Unknown Customer"
            if not norm_phone:
                self.ds.xray.append(CleaningAction("missing", "(blank name)", raw_name,
                                                   "Customer name was empty; parked under a placeholder for review", [prov]))
        if phone and norm_phone and norm_phone != str(phone).strip():
            self.ds.xray.append(CleaningAction("phone", str(phone), norm_phone, "Phone normalised to +92 format", [prov]))
        first = _first_key(raw_name)
        cands = [p for p in self._candidates(raw_name)
                 if not (norm_phone and p.phone and p.phone != norm_phone)  # rule 2: phone conflict blocks a name merge
                 and (not first or any(_first_key(n) in (None, first) for n in [p.name] + p.aliases))]  # rule 3: given names agree
        best, best_score = None, 0.0
        for p in cands:
            # compare the distinctive words only: a long shared "Departmental Store" must not make two shops look alike
            rc = _core(raw_name) or raw_name
            score = max(name_similarity(rc, _core(n) or n) for n in [p.name] + p.aliases)
            if score > best_score:
                best, best_score = p, score
        if not best or best_score < PARTY_MERGE_THRESHOLD:
            words = party_words(raw_name)
            hits = [p for p in cands
                    if words and any(words <= party_words(n) or party_words(n) <= words for n in [p.name] + p.aliases if party_words(n))]
            if len(hits) == 1:
                best, best_score = hits[0], 0.89
        if best and best_score >= PARTY_MERGE_THRESHOLD:
            why = f"spelling variant (similarity {best_score:.2f}, Roman-Urdu phonetic key '{phonetic_key(raw_name)}')"
            return self._merge(best, raw_name, prov, role, norm_phone, city, best_score, why)
        display = clean_display_name(raw_name)
        p = Party(name=display, roles=[role], phone=norm_phone, city=city, aliases=[raw_name] if display != raw_name else [],
                  provenance=[prov])
        if display != raw_name:
            self.ds.xray.append(CleaningAction("name", raw_name, display, "Cleaned name (spacing, capitals, honorific like 'bhai/sb' kept as alias)", [prov]))
        if p.id in self.ds.parties:  # same cleaned name; a different phone means a different shop
            other = self.ds.parties[p.id]
            if norm_phone and other.phone and other.phone != norm_phone:
                p = Party(name=display, roles=[role], phone=norm_phone, city=city, aliases=p.aliases, provenance=[prov],
                          id="P-" + hashlib.sha1(f"{display.lower()}|{norm_phone}".encode()).hexdigest()[:10])
            else:
                return self._merge(other, raw_name, prov, role, norm_phone, city, 0.97, "same name")
        self.ds.parties[p.id] = p
        self._index(p)
        self._n_indexed = len(self.ds.parties)
        return p

    def _merge(self, best: Party, raw_name: str, prov: Provenance, role: str, norm_phone: str | None, city: str | None,
               score: float, why: str) -> Party:
        if raw_name and raw_name not in best.aliases and raw_name != best.name:
            best.aliases.append(raw_name)
            self._index(best, raw_name)
            self.ds.xray.append(CleaningAction("merge_party", raw_name, best.name,
                                               f"Merged duplicate {role if role == 'supplier' else 'customer'}: {why}",
                                               [prov] + best.provenance[:1]))
        if role not in best.roles:
            best.roles.append(role)
        if norm_phone and not best.phone:
            best.phone = norm_phone
            self._phone.setdefault(norm_phone, best.id)
        best.city = best.city or city
        self._add_prov(best, prov)
        return best

    # ------------------------------------------------------------ items
    def item(self, raw_name: str, prov: Provenance, uom: str | None = None, price: float | None = None) -> Item:
        raw_name = (raw_name or "").strip() or "Unknown Item"
        cached = self._item_cache.get(raw_name.lower())
        if cached and cached in self.ds.items:
            it = self.ds.items[cached]
            if price and not it.sale_price:
                it.sale_price = price
            self._add_prov(it, prov)
            return it
        it = self._item(raw_name, prov, uom, price)
        self._item_cache[raw_name.lower()] = it.id
        return it

    def _item(self, raw_name: str, prov: Provenance, uom: str | None, price: float | None) -> Item:
        best, best_score = None, 0.0
        # 1) short form ("Surf 1kg", "Lipton") whose words all appear in exactly ONE known product;
        #    checked first so "Surf 1kg" is never fuzzy-matched to "Sufi 1kg". Price breaks a tie.
        words = set(item_key(raw_name).split())
        words = (words - GENERIC_ITEM_WORDS) or words
        cands = [it for it in self.ds.items.values() if words and words <= set(item_key(it.name).split())]
        if len(cands) > 1 and price:
            cands = [it for it in cands if it.sale_price and abs(it.sale_price - price) <= 0.05 * it.sale_price] or cands
        if len(cands) == 1 and len(words) <= 3:
            best, best_score = cands[0], 0.9
        else:
            for it in self.ds.items.values():
                score = max([item_similarity(raw_name, it.name)] + [item_similarity(raw_name, a) for a in it.aliases])
                if score > best_score:
                    best, best_score = it, score
        if best and best_score >= ITEM_MERGE_THRESHOLD:
            if raw_name not in best.aliases and raw_name.lower() != best.name.lower():
                best.aliases.append(raw_name)
                self.ds.xray.append(CleaningAction("merge_item", raw_name, best.name,
                                                   f"Same product written differently (similarity {best_score:.2f})", [prov]))
            if price and not best.sale_price:
                best.sale_price = price
            self._add_prov(best, prov)
            return best
        it = Item(name=_title_item(raw_name.strip()), uom=uom or "pcs", sale_price=price, provenance=[prov])
        if it.id in self.ds.items:
            return self.ds.items[it.id]
        self.ds.items[it.id] = it
        return it
