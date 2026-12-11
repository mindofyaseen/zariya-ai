"""Per-client WhatsApp chats at scale (one export per customer, e.g. a zip of 500-5000 chats).

Fast path first: deterministic rules read the common shapes of a distributor's chat
(owner confirms a delivery, customer reports a payment, customer promises to pay, customer
asks for goods). Only the lines that still look like a transaction go to the LLM, in
bounded parallel batches with a hard cap. Every number is converted by code.

In a 1:1 chat the party is the counterpart named in the file name ("WhatsApp Chat with X.txt"),
or matched by phone when the contact was not saved.
"""
from __future__ import annotations

import io
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from ..canonical import CleaningAction, Dataset, DocLine, Payment, Promise, Provenance, SalesDoc
from ..cleaning.normalize import parse_number, parse_qty_unit
from ..cleaning.resolver import Resolver
from .whatsapp import ChatMessage, parse_chat

ZIP_MAX_FILES = 20_000
ZIP_MAX_BYTES = 300 * 1024 * 1024  # uncompressed, zip-bomb guard

_COUNTERPART = re.compile(r"(?i)^whatsapp chat (?:with|-)\s*(.+?)\.txt$")
_NUM = r"\d+(?:\.\d+)?|ek|aik|do|teen|char|chaar|panch|paanch|chay|chhe|saat|aath|nau|das|bees"
_UNIT = r"ctn|ctns|carton|cartons|tin|tins|bori|bag|bags|darjan|dozen|kg|pcs|peti|box|pack|packet|bottle|bottles"
_SEGMENT = re.compile(rf"(?i)(?P<qty>{_NUM})\s+(?P<unit>{_UNIT})\s+(?P<item>[a-z0-9&.' ]+?)\s+(?:@\s*)?(?P<rate>[\d,]+(?:\.\d+)?\s*k?)\s*(?:wala|wali|walay|rate|per)\b")
_DELIVERY = re.compile(r"(?i)\b(bhej diye|bhej diya|bhej di|bheje hain|rawana kar diye|rawana kar diya|deliver kar diye|deliver kar diya|delivered|pohncha diye|pohancha diya|de diye|de diya)\b")
_REQUEST = re.compile(r"(?i)\b(bhej dein|bhej do|bhej dena|bhejna|chahiye|chahye|send kar do|order)\b")
_FUTURE = re.compile(r"(?i)\b(dunga|doonga|dun ga|kar dunga|kar doonga|karunga|karoonga|de dun|bhej dunga|bhej doonga|pakka)\b")
_PAY_AMT = re.compile(r"(?i)(?:rs\.?\s*)?(?P<amt>\d[\d,]*(?:\.\d+)?\s*(?:k|hazar|lakh)?)\s*(?:rs|rupay)?\s*(?:cash|easypaisa|easy paisa|jazzcash|jazz cash|bank transfer|transfer|online|ibft)?\s*(?:kar diye|kar diya|kiye|bhej diye|bhej diya|jama kara diye|jama kar diye|de diye|transfer kar diye)")
_PAY_WORD = re.compile(r"(?i)(easypaisa|easy paisa|jazzcash|jazz cash|bank transfer|transfer|cash|online|jama|ibft)")
_OWNER_CASH = re.compile(r"(?i)(?P<amt>\d[\d,]*(?:\.\d+)?\s*k?)\s*(?:rs\s*)?(?:cash\s*)?mil gaye")
_BILL = re.compile(r"(?i)\b(?:bill|total)\s*(?:rs\.?)?\s*(?P<amt>\d[\d,]*)")
_TXN_HINT = re.compile(r"(?i)(\d[\d,]{2,}|ctn|carton|bori|darjan|hisaab|hisab|bill|udhaar|payment|rupay|rs\b)")
_WEEKDAYS = {"somwar": 0, "peer": 0, "monday": 0, "mangal": 1, "tuesday": 1, "budh": 2, "wednesday": 2,
             "jumeraat": 3, "jumerat": 3, "thursday": 3, "jumma": 4, "juma": 4, "friday": 4, "hafta": 5,
             "saturday": 5, "itwar": 6, "itwaar": 6, "sunday": 6}


def counterpart_from_filename(filename: str) -> str | None:
    base = re.sub(r"\s+", " ", filename.rsplit("/", 1)[-1].replace("_", " ")).strip()  # uploads swap spaces for "_"
    base = re.sub(r"(?i)\.zip$", ".txt", base)
    m = _COUNTERPART.match(base)
    return m.group(1).strip() if m else None


def read_zip(content: bytes) -> list[tuple[str, str]]:
    """Return [(filename, text)] for every .txt in the zip, with size and count limits."""
    out: list[tuple[str, str]] = []
    total = 0
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        for info in z.infolist():
            if info.is_dir() or not info.filename.lower().endswith(".txt"):
                continue
            total += info.file_size
            if len(out) >= ZIP_MAX_FILES or total > ZIP_MAX_BYTES:
                raise ValueError("zip too large: at most 20,000 chats / 300 MB")
            out.append((info.filename.rsplit("/", 1)[-1], z.read(info).decode("utf-8", errors="replace")))
    return out


def is_client_chat(filename: str, msgs: list[ChatMessage]) -> bool:
    cp = counterpart_from_filename(filename)
    return bool(cp) and len({m.sender for m in msgs}) <= 2


def promise_due(said: str, text: str) -> str | None:
    t = text.lower()
    d = date.fromisoformat(said)
    if re.search(r"\bparson\b", t):
        return (d + timedelta(days=2)).isoformat()
    if re.search(r"\bkal\b", t):
        return (d + timedelta(days=1)).isoformat()
    if re.search(r"\bagl[ea] hafte\b|\bnext week\b", t):
        return (d + timedelta(days=7)).isoformat()
    for w, wd in _WEEKDAYS.items():
        if re.search(rf"\b{w}\b", t):
            ahead = (wd - d.weekday()) % 7 or 7
            return (d + timedelta(days=ahead)).isoformat()
    return None


def migrate_client_chats(files: list[tuple[str, str]], ds: Dataset | None = None, *, use_llm: bool = True,
                         max_llm_lines: int = 600, llm_batch: int = 40, llm_threads: int = 8) -> Dataset:
    """files: [(filename, text)] of 1:1 chat exports. Adds sales, payments and promises to ds."""
    ds = ds or Dataset()
    res = Resolver.for_ds(ds)
    st = {"chats": 0, "messages": 0, "transactional": 0, "read_by_rules": 0, "read_by_ai": 0,
          "order_requests": 0, "promises": 0, "ai_candidates": 0, "ai_skipped_over_cap": 0}
    leftovers: list[tuple[str, str, ChatMessage]] = []  # (file, counterpart, msg)
    for filename, text in files:
        msgs = parse_chat(text)
        cp = counterpart_from_filename(filename)
        if not cp:
            ds.warnings.append(f"{filename}: not a 1:1 chat export name; skipped")
            continue
        st["chats"] += 1
        st["messages"] += len(msgs)
        owner_senders = {m.sender for m in msgs if m.sender != cp}
        party = None
        last_sale: SalesDoc | None = None
        for m in msgs:
            body = m.text.strip()
            d = m.date or "2026-12-01"
            prov = Provenance("whatsapp", filename, f"line {m.line_no}", f"{m.sender}: {body}"[:300], 0.9)
            from_owner = m.sender in owner_senders
            if from_owner and _DELIVERY.search(body):
                segs = list(_SEGMENT.finditer(body))
                if segs:
                    party = party or res.party(cp, prov)
                    lines = []
                    for sg in segs:
                        qty, unit = parse_qty_unit(f"{sg.group('qty')} {sg.group('unit')}")
                        rate = parse_number(sg.group("rate"))
                        if qty is None or rate is None:
                            continue
                        it = res.item(sg.group("item").strip(), prov, uom=unit, price=rate)
                        lines.append(DocLine(it.id, qty, unit, rate))
                    if lines:
                        doc = SalesDoc(party.id, d, lines, provenance=[prov])
                        bm = _BILL.search(body)
                        if bm and abs((parse_number(bm.group("amt")) or 0) - doc.total) > 1:
                            ds.xray.append(CleaningAction("check", f"bill {bm.group('amt')}", f"lines = {doc.total:,.0f}",
                                                          "Bill total written in chat differs from qty x rate; kept qty x rate", [prov]))
                        ds.sales.append(doc)
                        last_sale = doc
                        st["transactional"] += 1; st["read_by_rules"] += 1
                        continue
            if from_owner:
                cm = _OWNER_CASH.search(body)
                if cm and last_sale is not None and last_sale.date == d:
                    last_sale.paid = round(last_sale.paid + (parse_number(cm.group("amt")) or 0), 2)
                    last_sale.provenance.append(prov)
                    st["transactional"] += 1; st["read_by_rules"] += 1
                    continue
            if not from_owner:
                if _FUTURE.search(body):
                    due = promise_due(d, body)
                    if due:
                        party = party or res.party(cp, prov)
                        am = re.search(r"\d[\d,]*(?:\.\d+)?(?:\s*k\b)?", body)
                        ds.promises.append(Promise(party.id, d, due, parse_number(am.group(0)) if am else None, [prov]))
                        st["promises"] += 1
                        continue
                pm = _PAY_AMT.search(body)
                if pm and _PAY_WORD.search(body) and not _REQUEST.search(body):
                    amt = parse_number(pm.group("amt"))
                    if amt and amt >= 50:
                        party = party or res.party(cp, prov)
                        ds.payments.append(Payment(party.id, d, amt, "in", [prov]))
                        st["transactional"] += 1; st["read_by_rules"] += 1
                        continue
                if _REQUEST.search(body):
                    st["order_requests"] += 1  # a request is not a sale; the owner's delivery message is
                    continue
            if _TXN_HINT.search(body) and re.search(r"\d", body) and not body.rstrip().endswith("?"):
                leftovers.append((filename, cp, m))
    st["ai_candidates"] = len(leftovers)
    if leftovers and use_llm:
        take = leftovers[:max_llm_lines]
        st["ai_skipped_over_cap"] = len(leftovers) - len(take)
        n_events = _llm_leftovers(take, ds, res, llm_batch, llm_threads)
        st["read_by_ai"] = n_events
        st["transactional"] += n_events
    elif leftovers:
        st["ai_skipped_over_cap"] = len(leftovers)
        ds.warnings.append(f"{len(leftovers)} chat lines looked like business but were not read (AI off)")
    for k, v in st.items():
        ds.stats[k] = ds.stats.get(k, 0) + v
    return ds


def _llm_leftovers(items: list[tuple[str, str, ChatMessage]], ds: Dataset, res: Resolver, batch: int, threads: int) -> int:
    """Bounded, parallel LLM pass over the lines the rules could not read. Returns events added."""
    from ..extract.events import events_to_dataset, llm_extract
    gid = {i: it for i, it in enumerate(items, start=1)}  # global line id -> (file, counterpart, msg)
    chunks = [list(gid.items())[i:i + batch] for i in range(0, len(gid), batch)]

    def run(chunk):
        lines = [(g, f"[{m.date}] {'customer' if m.sender == cp else 'owner'} ({cp}): {m.text}") for g, (f, cp, m) in chunk]
        try:
            return llm_extract(lines, "Separate 1:1 WhatsApp chats between Al-Noor Traders (owner, distributor) and its "
                                      "customers. Each line names the customer in brackets. Only completed deliveries and "
                                      "payments count; requests and questions are not transactions.")
        except Exception as e:  # model failure -> those lines stay unread and are reported
            ds.warnings.append(f"AI read failed for {len(chunk)} chat lines: {str(e)[:120]}")
            return []

    added = 0
    with ThreadPoolExecutor(max_workers=max(1, threads)) as ex:
        results = list(ex.map(run, chunks))
    for events in results:
        for e in events:
            g = int(e.get("source_line", 0))
            if g not in gid:
                continue
            f, cp, m = gid[g]
            e["party"] = cp  # 1:1 chat: the counterpart is the party, whatever the model wrote
            e["source_line"] = m.line_no
            before = len(ds.sales) + len(ds.payments)
            events_to_dataset([e], {m.line_no: (m.date or "2026-12-01", f"{m.sender}: {m.text}")}, "whatsapp", f, ds)
            added += (len(ds.sales) + len(ds.payments)) - before
    return added
