"""Business-event extraction shared by WhatsApp migration, live chat sync and photos.

The LLM only finds and labels spans of text (party name, item, quantity AS WRITTEN,
rate AS WRITTEN). All numbers are converted by deterministic code in cleaning.normalize.
A rule-based extractor is used as fallback (offline/tests) and as a cross-check.
"""
from __future__ import annotations

import re
from typing import Any

from ..canonical import CleaningAction, Dataset, DocLine, Payment, Provenance, PurchaseDoc, SalesDoc, StockLevel
from ..cleaning.normalize import parse_date, parse_number, parse_qty_unit
from ..cleaning.resolver import Resolver

EVENT_KINDS = ["sale", "purchase", "payment_in", "payment_out", "stock_count", "none"]

EVENTS_TOOL = {
    "name": "record_events",
    "description": "Record the business events found in the data. One event per real transaction.",
    "inputSchema": {"json": {
        "type": "object",
        "properties": {"events": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": EVENT_KINDS},
                "party": {"type": ["string", "null"], "description": "customer/supplier name exactly as written"},
                "lines": {"type": "array", "items": {"type": "object", "properties": {
                    "item": {"type": "string", "description": "product name as written"},
                    "qty": {"type": "string", "description": "quantity exactly as written, e.g. 'do', '2', '1.5'"},
                    "unit": {"type": ["string", "null"], "description": "unit as written e.g. ctn, carton, darjan, kg"},
                    "rate": {"type": ["string", "null"], "description": "per-unit price exactly as written e.g. '4.5k', '1,200'"}},
                    "required": ["item", "qty"]}},
                "amount": {"type": ["string", "null"], "description": "payment amount or bill total as written"},
                "paid": {"type": ["string", "null"], "description": "cash received/paid now, as written"},
                "date": {"type": ["string", "null"], "description": "date if written (dd/mm/yyyy)"},
                "source_line": {"type": "integer", "description": "line number the event came from"},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "note": {"type": "string", "description": "short English explanation of how you read it"}},
            "required": ["kind", "source_line", "confidence"]}}},
        "required": ["events"]}},
}

EXTRACT_SYSTEM = (
    "You read Pakistani small-business records written in Roman Urdu, Urdu and English (WhatsApp chats, "
    "khata pages, parchi/bill photos). Find real business transactions: sales on credit or cash (sale), "
    "goods bought from a supplier (purchase), money received from a customer (payment_in: jama, diye, "
    "wasool, bhej diye, received), money paid to a supplier (payment_out), stock counts (stock_count). "
    "Ignore greetings, chit-chat and questions (do not emit 'none' events for them). Copy numbers EXACTLY "
    "as written (do not compute or convert; '4.5k' stays '4.5k', 'do' stays 'do'). Copy names exactly as "
    "written including 'bhai/sb'. If the owner's own message says 'X ko diya/bheja' that is a sale to X. "
    "Use the shop owner's perspective. Always answer by calling record_events."
)


def llm_extract(lines: list[tuple[int, str]], context: str, image: dict | None = None) -> list[dict]:
    from ..ai.bedrock import converse
    numbered = "\n".join(f"{n}: {t}" for n, t in lines)
    content: list[dict] = []
    if image:
        content.append(image)
    content.append({"text": f"Context: {context}\n<data>\n{numbered}\n</data>"})
    out = converse(EXTRACT_SYSTEM, [{"role": "user", "content": content}], tools=[EVENTS_TOOL],
                   tool_choice="record_events", tier="strong")
    events: list[dict] = []
    for tu in out["tool_uses"]:
        if tu["name"] == "record_events":
            events.extend(validate_events(tu["input"].get("events", [])))
    for e in events:
        e["_model"] = out["model"]
    return events


def validate_events(events: Any) -> list[dict]:
    """Tool-argument validation: drop anything malformed (defence against prompt injection)."""
    ok = []
    if not isinstance(events, list):
        return ok
    for e in events[:500]:
        if not isinstance(e, dict) or e.get("kind") not in EVENT_KINDS or e.get("kind") == "none":
            continue
        e["confidence"] = float(min(1, max(0, e.get("confidence", 0.5) or 0.5)))
        lines, seen = [], set()
        for l in (e.get("lines") or [])[:50]:
            if not isinstance(l, dict) or not str(l.get("item", "")).strip():
                continue
            key = tuple(str(l.get(k) or "").strip().lower() for k in ("item", "qty", "unit", "rate"))
            if key in seen:  # the model sometimes repeats a line of ONE message: never count goods twice
                continue
            seen.add(key)
            lines.append(l)
        e["lines"] = lines
        for k in ("party", "amount", "paid", "date", "note"):
            if e.get(k) is not None:
                e[k] = str(e[k])[:200]
        ok.append(e)
    return ok


# ------------------------------------------------------------------ rule-based fallback
_SALE_RE = re.compile(
    r"(?i)^(?P<party>[a-z][a-z .]{1,40}?)\s+(?:ko|ke liye|k liye)\s+(?P<qty>\d+(?:\.\d+)?|[a-z]+)\s*(?P<unit>ctn|carton|cartons|crtn|darjan|dozen|kg|kilo|pcs|bori|bag|box|dabba|peti|coil|coils|roll|tin)?\s+(?P<item>[a-z0-9 .]+?)\s*(?:@|rate|ka|ki|ke|,)?\s*(?P<rate>[\d.,]+\s*k?)?\s*(?:wala|walay|per)?\s*(?:diya|diye|di|bheja|bheje|bhej diya|bhej diye|de diye|de diya|bech|becha|sale)?\b.*$")
_PAY_RE = re.compile(r"(?i)^(?P<party>[a-z][a-z .]{1,40}?)\s+(?:ne|se)\s+(?P<amt>[\d.,]+\s*k?|[a-z ]+?(?:hazar|sau|lakh))\s*(?:rs|rupay|rupees)?\s*(?:jama|diye|de diye|bheje|bhej diye|wasool|received|payment|online)")


_MONEY_WORD = re.compile(r"(?i)^(hazar|hazaar|hzr|lakh|lac|rupay|rupaye|rupees?|rs\.?|pkr|k)(\W|$)")  # "10 hazar denge" is money, not an item


def rule_extract(lines: list[tuple[int, str]]) -> list[dict]:
    events = []
    for n, text in lines:
        t = text.strip()
        m = _PAY_RE.match(t)
        if m:
            events.append({"kind": "payment_in", "party": m.group("party").strip(), "lines": [], "amount": m.group("amt"),
                           "source_line": n, "confidence": 0.7, "note": "rule: payment pattern"})
            continue
        m = _SALE_RE.match(t)
        if m and parse_number(m.group("qty")) is not None and not _MONEY_WORD.match(m.group("item").strip()):
            events.append({"kind": "sale", "party": m.group("party").strip(), "lines": [{
                "item": m.group("item").strip(), "qty": m.group("qty"), "unit": m.group("unit"), "rate": m.group("rate")}],
                "source_line": n, "confidence": 0.6, "note": "rule: sale pattern"})
    return events


# "Monday ko 10 hazar denge" / "budh ko 40,000 kar dunga" is a PROMISE (future), not money received
_PROMISE = re.compile(r"(?i)\b(dunga|dungi|doonga|denge|dengay|dega|degi|karunga|karenge|kar dunga|kar denge|bhejunga|bhejenge|bhej dunga|bhej denge|de dunga|de denge|will pay|will send)\b")
_DONE = re.compile(r"(?i)\b(diye|diya|di|de diye|kar diye|kar diya|bhej diye|bhej diya|bheje|mil gaye|mil gaya|mila|jama|wasool|received|transfer kar|sent)\b")


def _drop_double_payments(events: list[dict], line_lookup: dict | None = None) -> list[dict]:
    """Deterministic checks on what the model calls a payment:
    - '10 Dalda diye, 2000 cash mila' is ONE sale with paid=2000, not a sale plus a separate payment
    - a payment on the same line as a sale/purchase is that bill's total ("rawana kar diya, bill 72,500")
    - a future promise ("Monday ko 10 hazar denge") is not a payment"""
    paid = {((e.get("party") or "").strip().lower(), parse_number(e.get("paid"))) for e in events if e.get("kind") == "sale" and parse_number(e.get("paid"))}
    goods_lines = {int(e.get("source_line", -1)) for e in events if e.get("kind") in ("sale", "purchase")}
    out = []
    for e in events:
        if e.get("kind") in ("payment_in", "payment_out"):
            if e["kind"] == "payment_in" and ((e.get("party") or "").strip().lower(), parse_number(e.get("amount"))) in paid:
                continue
            n = int(e.get("source_line", -1))
            if n in goods_lines and not parse_number(e.get("paid")):
                continue
            raw = (line_lookup or {}).get(n, ("", ""))[1]
            if raw and _PROMISE.search(raw) and not _DONE.search(raw):
                continue
        out.append(e)
    return out


# ------------------------------------------------------------------ events -> canonical
def events_to_dataset(events: list[dict], line_lookup: dict[int, tuple[str, str]], source: str, file: str,
                      ds: Dataset | None = None, default_date: str = "2026-12-01") -> Dataset:
    """line_lookup: line_no -> (date_iso, raw_text). Builds canonical docs with provenance."""
    ds = ds or Dataset()
    res = Resolver.for_ds(ds)
    events = _drop_double_payments(events, line_lookup)
    for e in events:
        n = int(e.get("source_line", 0))
        d_iso, raw = line_lookup.get(n, (default_date, ""))
        prov = Provenance(source, file, f"line {n}" if source != "photo" else f"photo line {n}", raw, e.get("confidence", 0.5))
        d = parse_date(e.get("date"), None) or d_iso or default_date
        kind = e["kind"]
        if kind in ("payment_in", "payment_out"):
            amt = parse_number(e.get("amount"))
            if not amt or not e.get("party"):
                ds.warnings.append(f"{file} line {n}: payment without amount/party skipped")
                continue
            party = res.party(e["party"], prov, role="customer" if kind == "payment_in" else "supplier")
            if str(e.get("amount")).strip() != f"{amt:g}":
                ds.xray.append(CleaningAction("number", str(e.get("amount")), f"{amt:g}", "Converted written amount to a number", [prov]))
            ds.payments.append(Payment(party.id, d, amt, "in" if kind == "payment_in" else "out", [prov]))
            continue
        doc_lines = []
        for l in e.get("lines", []):
            qty, unit = parse_qty_unit(f"{l.get('qty', '')} {l.get('unit') or ''}".strip())
            if qty is None:
                ds.warnings.append(f"{file} line {n}: could not read quantity '{l.get('qty')}'")
                continue
            raw_q = f"{l.get('qty', '')} {l.get('unit') or ''}".strip()
            if raw_q.lower() != f"{qty:g} {unit}" and raw_q.lower() != f"{qty:g}":
                ds.xray.append(CleaningAction("unit", raw_q, f"{qty:g} {unit}", "Read quantity and unit from Roman Urdu text", [prov]))
            rate = parse_number(l.get("rate"))
            if l.get("rate") and rate is not None and str(l["rate"]).strip() != f"{rate:g}":
                ds.xray.append(CleaningAction("number", str(l["rate"]), f"{rate:g}", "Converted written price to a number", [prov]))
            item = res.item(str(l["item"]), prov, uom=unit, price=rate if kind == "sale" else None)
            if rate is None:
                rate = (item.sale_price if kind == "sale" else item.cost_price) or 0
                ds.xray.append(CleaningAction("missing", "(no rate)", f"{rate:g}", "Rate not written; used last known price for this item", [prov]))
            if kind == "stock_count":
                ds.stock.append(StockLevel(item.id, qty, unit, [prov]))
            else:
                doc_lines.append(DocLine(item.id, qty, unit, rate))
        if kind in ("sale", "purchase") and doc_lines:
            party = res.party(e.get("party") or "", prov, role="customer" if kind == "sale" else "supplier")
            paid = parse_number(e.get("paid")) or 0
            klass = SalesDoc if kind == "sale" else PurchaseDoc
            (ds.sales if kind == "sale" else ds.purchases).append(klass(party.id, d, doc_lines, paid=paid, provenance=[prov]))
    return ds
