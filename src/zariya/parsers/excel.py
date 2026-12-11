"""Excel / CSV parser. Detects what each sheet is (customers, items, stock, sales ledger,
purchases, khata/udhaar) from messy English / Roman-Urdu headers, then builds canonical
records with cell-level provenance ("Sales!C7")."""
from __future__ import annotations

import csv
import io
from collections import OrderedDict
from typing import Any, Callable

from ..canonical import CleaningAction, Dataset, DocLine, OpeningBalance, Payment, Provenance, PurchaseDoc, SalesDoc, StockLevel
from ..cleaning.normalize import parse_date, parse_number, parse_qty_unit
from ..cleaning.resolver import Resolver

HEADER_SYNONYMS: dict[str, list[str]] = {
    "party": ["customer", "customer name", "party", "party name", "name", "naam", "grahak", "client", "buyer",
              "shop", "dukan", "account", "customer/shop"],
    "supplier": ["supplier", "vendor", "supplier name", "company", "seller", "distributor"],
    "phone": ["phone", "mobile", "cell", "contact", "number", "phone no", "mobile no", "whatsapp", "ph"],
    "city": ["city", "area", "shehar", "location", "address", "town"],
    "item": ["item", "product", "item name", "product name", "maal", "cheez", "description", "sku", "article"],
    "qty": ["qty", "quantity", "miqdar", "tadaad", "pcs", "units", "nag", "qty."],
    "unit": ["unit", "uom", "packing"],
    "rate": ["rate", "price", "unit price", "qeemat", "bhao", "rate/unit", "sale price", "price/unit"],
    "cost": ["cost", "cost price", "purchase price", "khareed"],
    "amount": ["amount", "total", "raqam", "bill", "total amount", "net", "value"],
    "paid": ["paid", "received", "wasool", "jama", "cash received", "payment", "recvd", "cash"],
    "date": ["date", "tareekh", "tarikh", "day", "dated"],
    "stock": ["stock", "in stock", "balance qty", "maujood", "closing stock", "on hand", "available", "qty in hand"],
    "udhaar": ["udhaar", "udhar", "baqaya", "balance", "outstanding", "receivable", "due", "credit", "baki", "baaki"],
    "invoice": ["invoice", "invoice no", "bill no", "inv", "parchi no", "receipt"],
    "per_carton": ["per carton", "pcs/ctn", "units per carton", "packing size"],
    "credit_limit": ["credit limit", "limit", "udhaar limit", "udhaar had", "had", "credit had"],
}


def _norm_header(h: Any) -> str:
    return " ".join(str(h or "").strip().lower().replace("_", " ").replace(".", " ").split())


def map_headers(headers: list[Any], llm_mapper: Callable[[list[str]], dict[str, str]] | None = None) -> dict[str, int]:
    """Return canonical_field -> column index. Exact synonym, then contains-match, then optional LLM."""
    mapping: dict[str, int] = {}
    normed = [_norm_header(h) for h in headers]
    for field, syns in HEADER_SYNONYMS.items():
        for idx, h in enumerate(normed):
            if h in syns and idx not in mapping.values():
                mapping.setdefault(field, idx)
    for field, syns in HEADER_SYNONYMS.items():
        if field in mapping:
            continue
        for idx, h in enumerate(normed):
            if idx in mapping.values() or not h:
                continue
            if any(s in h for s in syns if len(s) > 3):
                mapping[field] = idx
                break
    unknown = [normed[i] for i in range(len(normed)) if normed[i] and i not in mapping.values()]
    if unknown and llm_mapper:
        try:
            for header, field in llm_mapper(unknown).items():
                if field in HEADER_SYNONYMS and field not in mapping and header in normed:
                    mapping[field] = normed.index(header)
        except Exception:  # LLM is an optional helper; deterministic mapping still stands
            pass
    return mapping


def classify_sheet(sheet_name: str, m: dict[str, int]) -> str:
    n = sheet_name.lower()
    if "item" in m and "stock" in m and "party" not in m:
        return "stock"
    if ("party" in m or "supplier" in m) and "item" in m and ("qty" in m or "amount" in m):
        if "supplier" in m or any(w in n for w in ("purchase", "khareed", "kharid", "supplier", "buying")):
            return "purchases"
        return "sales"
    if "party" in m and "udhaar" in m and not ({"phone", "city", "credit_limit"} & set(m)):
        return "openings"
    if "party" in m or "supplier" in m:
        return "parties"
    if "item" in m:
        return "items"
    return "unknown"


def _col(idx: int) -> str:
    s = ""
    idx += 1
    while idx:
        idx, r = divmod(idx - 1, 26)
        s = chr(65 + r) + s
    return s


def read_tables(filename: str, content: bytes) -> list[tuple[str, list[list[Any]]]]:
    """Return [(sheet_name, rows)] for xlsx or csv."""
    if filename.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
        return [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]
    text = content.decode("utf-8-sig", errors="replace")
    return [(filename.rsplit(".", 1)[0], [row for row in csv.reader(io.StringIO(text))])]


def parse_tables(filename: str, content: bytes, ds: Dataset | None = None,
                 llm_mapper: Callable[[list[str]], dict[str, str]] | None = None,
                 today: str = "2026-12-01") -> Dataset:
    ds = ds or Dataset()
    res = Resolver.for_ds(ds)
    kind_src = "csv" if filename.lower().endswith(".csv") else "excel"
    for sheet, rows in read_tables(filename, content):
        # header row = first row with >= 2 non-empty cells
        hdr_i = next((i for i, r in enumerate(rows) if sum(1 for c in r if c not in (None, "")) >= 2), None)
        if hdr_i is None:
            continue
        headers = rows[hdr_i]
        m = map_headers(headers, llm_mapper)
        kind = classify_sheet(sheet, m)
        # "Udhaar on 31/10/2026": the opening balance date is written in the header
        sheet_today = today
        if "udhaar" in m:
            import re as _re
            dm = _re.search(r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}", str(headers[m["udhaar"]] or ""))
            sheet_today = parse_date(dm.group(0), today) if dm else today
        if kind == "unknown":
            ds.warnings.append(f"{filename}/{sheet}: could not recognise columns {headers}")
            continue
        docs: "OrderedDict[tuple, SalesDoc | PurchaseDoc]" = OrderedDict()
        last_date = today
        for r_i in range(hdr_i + 1, len(rows)):
            row = rows[r_i]
            if not any(c not in (None, "") for c in row):
                continue
            g = lambda f: (row[m[f]] if f in m and m[f] < len(row) else None)  # noqa: E731
            raw = " | ".join(str(c) for c in row if c not in (None, ""))
            loc = lambda f: f"{sheet}!{_col(m[f])}{r_i + 1}" if f in m else f"{sheet}!row {r_i + 1}"  # noqa: E731
            prov = Provenance(kind_src, filename, f"{sheet}!row {r_i + 1}", raw)

            if kind == "parties":
                role = "supplier" if "supplier" in m and g("supplier") else "customer"
                party = res.party(str(g("party") or g("supplier") or ""), prov, role=role, phone=g("phone"),
                                  city=(str(g("city")).strip() if g("city") else None))
                if g("credit_limit") not in (None, ""):
                    party.credit_limit = _num(ds, g("credit_limit"), prov, loc("credit_limit"))
                if g("udhaar") not in (None, ""):
                    _opening(ds, res, g("party"), g("udhaar"), prov, sheet_today, loc("udhaar"), phone=g("phone"))
                continue
            if kind == "openings":
                _opening(ds, res, g("party"), g("udhaar"), prov, sheet_today, loc("udhaar"), phone=g("phone"))
                continue
            if kind in ("items", "stock"):
                price = _num(ds, g("rate"), prov, loc("rate"))
                qty, unit = parse_qty_unit(g("stock") if kind == "stock" else None, default_unit=_unit(g("unit")))
                it = res.item(str(g("item") or ""), prov, uom=_unit(g("unit")), price=price)
                if g("cost") not in (None, ""):
                    it.cost_price = _num(ds, g("cost"), prov, loc("cost"))
                if g("per_carton") not in (None, ""):
                    it.units_per_carton = int(parse_number(g("per_carton")) or 0) or None
                if kind == "stock":
                    _note_qty(ds, g("stock"), qty, unit, prov)
                    if qty is None:
                        ds.xray.append(CleaningAction("missing", "(blank stock)", "0", "Stock quantity missing; set to 0 and flagged", [prov]))
                        qty = 0
                    if any(st.item_id == it.id for st in ds.stock):
                        ds.xray.append(CleaningAction("check", f"stock {qty:g} {unit}", "ignored",
                                                      f"Second stock row for '{it.name}' (duplicate item); kept the first count, flagged for review", [prov]))
                        continue
                    ds.stock.append(StockLevel(it.id, qty, unit, [prov]))
                continue

            # sales / purchases ledger
            is_purchase = kind == "purchases"
            pname = g("supplier") if is_purchase and "supplier" in m else g("party")
            party = res.party(str(pname or ""), prov, role="supplier" if is_purchase else "customer", phone=g("phone"))
            d_raw = g("date")
            d = parse_date(d_raw, None)
            if d is None:
                ds.xray.append(CleaningAction("date", str(d_raw or "(blank date)"), last_date,
                                              "Unreadable or missing date; used previous row's date (flagged)", [prov]))
                d = last_date
            last_date = d
            if not g("item") and g("paid") not in (None, ""):
                amt = _num(ds, g("paid"), prov, loc("paid"))
                if amt:
                    ds.payments.append(Payment(party.id, d, amt, "out" if is_purchase else "in", [prov]))
                continue
            qty, unit = parse_qty_unit(g("qty"), default_unit=_unit(g("unit")))
            _note_qty(ds, g("qty"), qty, unit, prov)
            rate = _num(ds, g("rate"), prov, loc("rate"))
            amount = _num(ds, g("amount"), prov, loc("amount"))
            item = res.item(str(g("item") or ""), prov, uom=unit, price=None if is_purchase else rate)
            if qty is None:
                qty = 1.0 if amount else 0
                ds.xray.append(CleaningAction("missing", "(blank qty)", str(qty), "Quantity missing; assumed 1 (flagged)", [prov]))
            if rate is None and amount:
                rate = round(amount / qty, 2) if qty else amount
                ds.xray.append(CleaningAction("missing", "(blank rate)", f"{rate:g}", f"Rate computed from amount {amount:g} ÷ qty {qty:g}", [prov]))
            if rate is None:
                rate = item.sale_price or 0
                ds.xray.append(CleaningAction("missing", "(blank rate)", f"{rate:g}", "Rate missing; used item's known price", [prov]))
            if amount and abs(amount - qty * rate) > max(1, 0.01 * amount):
                ds.xray.append(CleaningAction("check", f"amount {amount:g}", f"{qty:g} × {rate:g} = {qty * rate:g}",
                                              "Amount does not match qty × rate; kept qty × rate and flagged for review", [prov]))
            line = DocLine(item.id, qty, unit, rate)
            key = (g("invoice") or "", party.id, d)
            if key not in docs:
                klass = PurchaseDoc if is_purchase else SalesDoc
                docs[key] = klass(party.id, d, [], provenance=[], ref=str(g("invoice") or "").strip())
            doc = docs[key]
            doc.lines.append(line)
            doc.provenance.append(prov)
            paid = _num(ds, g("paid"), prov, loc("paid"))
            if paid:
                doc.paid = round(doc.paid + paid, 2)
        for doc in docs.values():
            doc.id = ""
            doc.__post_init__()
            (ds.purchases if isinstance(doc, PurchaseDoc) else ds.sales).append(doc)
    return ds


def _unit(v: Any) -> str:
    from ..cleaning.normalize import normalize_unit
    return (normalize_unit(str(v)) or "pcs") if v else "pcs"


def _num(ds: Dataset, v: Any, prov: Provenance, where: str) -> float | None:
    if v in (None, ""):
        return None
    n = parse_number(v)
    if n is not None and not isinstance(v, (int, float)) and str(v).strip() not in (f"{n:g}", f"{n:.2f}", str(int(n)) if n == int(n) else ""):
        ds.xray.append(CleaningAction("number", str(v), f"{n:g}", f"Converted written amount to a number ({where})", [prov]))
    if n is None:
        ds.xray.append(CleaningAction("number", str(v), "(blank)", f"Could not read a number at {where}; left blank for review", [prov]))
    return n


def _note_qty(ds: Dataset, raw: Any, qty: float | None, unit: str, prov: Provenance) -> None:
    if raw in (None, "") or isinstance(raw, (int, float)) or qty is None:
        return
    if str(raw).strip().lower() not in (f"{qty:g}", f"{qty:g} {unit}", f"{qty:g}{unit}"):
        ds.xray.append(CleaningAction("unit", str(raw), f"{qty:g} {unit}", "Read quantity and unit from text", [prov]))


def _opening(ds: Dataset, res: Resolver, name: Any, amount: Any, prov: Provenance, today: str, where: str, phone: Any = None) -> None:
    party = res.party(str(name or ""), prov, phone=phone)
    amt = _num(ds, amount, prov, where)
    if amt:
        ds.openings.append(OpeningBalance(party.id, amt, today, [prov]))
