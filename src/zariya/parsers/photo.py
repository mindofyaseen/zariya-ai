"""Photo of a parchi / bill / khata page -> transcript lines + events (Bedrock vision).
Provenance points to the transcribed line of the photo ("photo line 3")."""
from __future__ import annotations

import copy
import re

from ..ai.bedrock import converse, image_block
from ..cleaning.normalize import parse_number
from ..canonical import Dataset
from ..extract.events import EVENTS_TOOL, EXTRACT_SYSTEM, events_to_dataset, validate_events

PHOTO_TOOL = copy.deepcopy(EVENTS_TOOL)
PHOTO_TOOL["name"] = "record_photo"
PHOTO_TOOL["description"] = "Transcribe the photo line by line, then record the business events it contains."
PHOTO_TOOL["inputSchema"]["json"]["properties"]["transcript"] = {
    "type": "array", "items": {"type": "string"},
    "description": "Each handwritten/printed line exactly as written, top to bottom. Line numbers start at 1."}
PHOTO_TOOL["inputSchema"]["json"]["properties"]["doc_type"] = {
    "type": "string", "enum": ["sale_parchi", "purchase_bill", "khata_page", "payment_receipt", "stock_list", "other"]}
PHOTO_TOOL["inputSchema"]["json"]["required"] = ["transcript", "events", "doc_type"]


def read_photo(filename: str, data: bytes, ds: Dataset | None = None, hint: str = "") -> tuple[Dataset, dict]:
    fmt = filename.rsplit(".", 1)[-1].lower()
    if fmt not in ("png", "jpeg", "jpg", "webp", "gif"):
        fmt = "jpeg"
    out = converse(EXTRACT_SYSTEM + " For photos: first transcribe every line, then record events whose "
                   "source_line refers to your transcript line numbers. A sale parchi lists items sold to the "
                   "customer named at the top.",
                   [{"role": "user", "content": [image_block(data, fmt), {"text": f"<data>Photo '{filename}'. {hint}</data>"}]}],
                   tools=[PHOTO_TOOL], tool_choice="record_photo", tier="strong")
    payload = next((t["input"] for t in out["tool_uses"] if t["name"] == "record_photo"), {"transcript": [], "events": []})
    transcript = [str(x)[:300] for x in payload.get("transcript", [])][:200]
    events = validate_events(payload.get("events", []))
    method = "model-events"
    rule_events = parchi_events(transcript, payload.get("doc_type", "other"))
    if rule_events:  # numbers and structure from code; the model only transcribed the lines
        events, method = rule_events, "transcript-rules"
    lookup = {i + 1: ("", t) for i, t in enumerate(transcript)}
    ds = events_to_dataset(events, lookup, "photo", filename, ds)
    return ds, {"transcript": transcript, "doc_type": payload.get("doc_type", "other"), "events": events,
                "model": out["model"], "cached": out.get("cached", False), "method": method}


# ------------------------------------------------------------------ deterministic parchi reader
_ITEM_RE = re.compile(r"^(?P<item>.*?[A-Za-z\u0600-\u06ff].*?)\s+(?P<qty>\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-z]+)?\s*(?:x|X|\u00d7|\*|@)\s*"
                      r"(?:Rs\.?\s*)?(?P<rate>\d[\d,]*(?:\.\d+)?k?)\s*(?:/-)?\s*$")
_DATE_RE = re.compile(r"\b(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})\b")
_TOTAL_RE = re.compile(r"\b(total|kul|grand total|tl)\b", re.I)
_PAID_RE = re.compile(r"\b(jama|cash|wasool|received|paid|advance|naqad)\b", re.I)
_NOISE_RE = re.compile(r"\b(parchi|bill|invoice|date|cash memo|memo)\b|[-:]", re.I)


def _is_own(text: str) -> bool:
    t = text.lower()
    from ..context import own_business_names
    return any(n.lower() in t for n in own_business_names())


def _clean_header(text: str) -> str:
    t = _DATE_RE.sub(" ", text)
    t = re.sub(r"\(.*?\)", " ", t)
    t = re.sub(r"^\s*to\s*:?", " ", t, flags=re.I)
    t = _NOISE_RE.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip(" .,")


def parchi_events(transcript: list[str], doc_type: str) -> list[dict]:
    """Turn transcript lines of a parchi/bill into ONE sale or purchase event (+ paid amount), using rules only.
    Returns [] when no item line is recognised (then the model's own events are used)."""
    items, header, total, paid, date = [], [], None, None, None
    for n, line in enumerate(transcript, start=1):
        if not date and (m := _DATE_RE.search(line)):
            date = m.group(1)
        m = _ITEM_RE.match(line.strip())
        if m and not _TOTAL_RE.search(m.group("item")):
            items.append((n, {"item": m.group("item").strip(), "qty": m.group("qty"), "unit": m.group("unit"), "rate": m.group("rate")}))
            continue
        num = re.findall(r"\d[\d,]*(?:\.\d+)?k?", _DATE_RE.sub(" ", line))
        if _TOTAL_RE.search(line) and num:
            total = num[-1]
            if re.search(r"\b(udhaar|udhar|credit|baqi)\b", line, re.I):
                paid = paid or "0"
            continue
        if _PAID_RE.search(line) and num:
            paid = num[-1]
            continue
        if not items:
            header.append(line)
    if not items:
        return []
    own_top = bool(header) and _is_own(header[0])
    to_own = any(re.match(r"^\s*.*\bto\s*:?\s*", h, re.I) and _is_own(h.split(":", 1)[-1]) for h in header)
    if own_top:
        kind = "sale"  # our own letterhead: we issued it
    elif to_own:
        kind = "purchase"  # addressed to us: a supplier's bill
    else:
        kind = "purchase" if doc_type == "purchase_bill" else "sale"
    names = [_clean_header(h) for h in header if not _is_own(h) and not re.search(r"\bto\s*:", h, re.I)]
    names = [x for x in names if re.search(r"[A-Za-z\u0600-\u06ff]{3,}", x)]
    party = names[0] if names else None
    computed = sum((parse_number(l["qty"]) or 0) * (parse_number(l["rate"]) or 0) for _, l in items)
    note = f"rules: {len(items)} item line(s) read from transcript"
    if total and parse_number(total) is not None and abs(parse_number(total) - computed) > 1:
        note += f"; written total {total} differs from computed {computed:,.0f}"
    return [{"kind": kind, "party": party, "date": date, "lines": [l for _, l in items], "amount": total, "paid": paid,
             "source_line": items[0][0], "confidence": 0.9, "note": note}]
