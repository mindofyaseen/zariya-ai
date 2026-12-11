"""Three sources, one truth: reconcile WhatsApp / parchi documents against the books (Excel).

The same sale often appears in the sheet, in the chat and on a parchi. We match them on
party + date window + items (or amount), keep ONE record and attach every proof.

Findings (all numbers computed here, never by the LLM):
  leakage              goods delivered per WhatsApp/parchi with no record in the books ("Rs X unbilled")
  payment_not_in_books money received per WhatsApp with no receipt in the books (udhaar is overstated)
  mismatch             "Galti Pakar": the same transaction with different numbers in different sources
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date

from .canonical import Dataset, Payment, SalesDoc

DATE_WINDOW_DAYS = 3
AMOUNT_TOLERANCE = 0.01
BOOK_SOURCES = {"excel", "csv"}


def _is_book(doc) -> bool:
    return bool(doc.provenance) and doc.provenance[0].source in BOOK_SOURCES


def _days(a: str, b: str) -> int:
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _proofs(prov) -> list[dict]:
    return [{"cite": p.cite(), "source": p.source, "raw": p.raw[:240]} for p in prov[:4]]


def _fid(*parts) -> str:
    return "F-" + hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:10]


def _source_name(doc) -> str:
    return {"whatsapp": "WhatsApp", "photo": "parchi photo", "message": "message"}.get(doc.provenance[0].source, doc.provenance[0].source)


def reconcile(ds: Dataset) -> dict:
    """Mutates ds: merges duplicates into the book record, flags the rest, fills ds.findings."""
    book_sales = [s for s in ds.sales if _is_book(s)]
    if not book_sales:
        return {"matched": 0, "leakage": 0, "mismatch": 0, "payment_not_in_books": 0, "skipped": "no books to compare with"}
    lo, hi = min(s.date for s in book_sales), max(s.date for s in book_sales)
    by_party: dict[str, list[SalesDoc]] = defaultdict(list)
    for s in book_sales:
        by_party[s.party_id].append(s)
    used: set[tuple[str, str]] = set()  # (book doc, source file): each file can confirm a book record once
    keep: list[SalesDoc] = []
    findings: list[dict] = []
    mismatch_of: dict[str, dict] = {}  # book doc -> its Galti finding (a 2nd source with the same numbers is extra proof)
    leaks: list[tuple[SalesDoc, dict]] = []  # chat/parchi-only deliveries, to merge the same delivery seen in 2 chats
    matched = 0
    for doc in ds.sales:
        if _is_book(doc):
            keep.append(doc)
            continue
        best, best_key = None, None
        items = {l.item_id for l in doc.lines}
        src_file = doc.provenance[0].file if doc.provenance else ""
        for b in by_party.get(doc.party_id, []):
            if (b.id, src_file) in used or _days(b.date, doc.date) > DATE_WINDOW_DAYS:
                continue
            overlap = len(items & {l.item_id for l in b.lines}) / max(1, len(items | {l.item_id for l in b.lines}))
            amount_ok = b.total and abs(b.total - doc.total) <= AMOUNT_TOLERANCE * b.total
            if overlap == 0 and not amount_ok:
                continue
            key = (overlap, amount_ok, -_days(b.date, doc.date))
            if best_key is None or key > best_key:
                best, best_key = b, key
        party = ds.parties[doc.party_id].name
        if best is None:
            same = next((f for d, f in leaks if d.party_id == doc.party_id and _days(d.date, doc.date) <= DATE_WINDOW_DAYS
                         and abs(d.total - doc.total) <= AMOUNT_TOLERANCE * max(1, d.total)
                         and d.provenance and doc.provenance and d.provenance[0].file != doc.provenance[0].file), None)
            if same:  # the same delivery reported in two chats / a chat and a parchi: one leakage, two proofs
                same["proofs"].extend(_proofs(doc.provenance))
                matched += 1
                continue
            if lo <= doc.date <= hi:
                doc.flags.append("only_in_" + doc.provenance[0].source)
                findings.append({"id": _fid("leak", doc.id), "kind": "leakage", "party_id": doc.party_id, "party": party,
                                 "date": doc.date, "amount": doc.total, "doc_id": doc.id,
                                 "summary": f"{party} ko {doc.date} ko Rs {doc.total:,.0f} ka maal gaya ({_source_name(doc)} mein), "
                                            f"lekin books mein iska bill nahi hai.",
                                 "proofs": _proofs(doc.provenance)})
                leaks.append((doc, findings[-1]))
            keep.append(doc)
            continue
        used.add((best.id, src_file))
        matched += 1
        diffs = _line_diffs(ds, best, doc)
        best.provenance.extend(doc.provenance[:3])
        prev = mismatch_of.get(best.id)
        if diffs and prev and abs(prev["other_total"] - doc.total) <= AMOUNT_TOLERANCE * max(1, doc.total):
            prev["proofs"].extend(_proofs(doc.provenance))  # same Galti confirmed by another source: one finding
        elif diffs:
            best.flags.append("mismatch")
            findings.append({"id": _fid("mis", best.id, doc.id), "kind": "mismatch", "party_id": best.party_id, "party": party,
                             "date": best.date, "amount": round(doc.total - best.total, 2), "doc_id": best.id,
                             "book_total": best.total, "other_total": doc.total, "other_source": _source_name(doc),
                             "diffs": diffs,
                             "summary": f"{party}, {best.date}: books mein Rs {best.total:,.0f}, {_source_name(doc)} mein "
                                        f"Rs {doc.total:,.0f}. " + "; ".join(d["text"] for d in diffs),
                             "decision": "books value kept until the owner decides",
                             "proofs": _proofs(best.provenance[:1]) + _proofs(doc.provenance)})
            mismatch_of[best.id] = findings[-1]
    ds.sales = keep

    pay_findings, pay_matched = _reconcile_payments(ds, lo, hi)
    findings.extend(pay_findings)
    ds.findings = findings
    out = {"matched": matched + pay_matched, "leakage": sum(1 for f in findings if f["kind"] == "leakage"),
           "leakage_amount": round(sum(f["amount"] for f in findings if f["kind"] == "leakage"), 2),
           "mismatch": sum(1 for f in findings if f["kind"] == "mismatch"),
           "payment_not_in_books": sum(1 for f in findings if f["kind"] == "payment_not_in_books"),
           "payment_not_in_books_amount": round(sum(f["amount"] for f in findings if f["kind"] == "payment_not_in_books"), 2)}
    ds.stats["reconcile"] = out
    return out


class _Agg:
    def __init__(self, qty: float, rate: float):
        self.qty, self.rate = qty, rate


def _per_item(lines) -> dict:
    out: dict = {}
    for l in lines:
        a = out.get(l.item_id)
        if a is None:
            out[l.item_id] = _Agg(l.qty, l.rate)
        else:  # quantity-weighted rate
            tot = a.qty + l.qty
            a.rate = (a.rate * a.qty + l.rate * l.qty) / tot if tot else a.rate
            a.qty = tot
    return out


def _line_diffs(ds: Dataset, book: SalesDoc, other: SalesDoc) -> list[dict]:
    diffs = []
    bl, ol = _per_item(book.lines), _per_item(other.lines)  # "do darjan" + "4 darjan" rows of one bill = 6 darjan
    for iid in sorted(set(bl) | set(ol)):
        name = ds.items[iid].name if iid in ds.items else iid
        b, o = bl.get(iid), ol.get(iid)
        if b and o:
            if abs(b.qty - o.qty) > 1e-6:
                diffs.append({"item": name, "field": "qty", "books": b.qty, "other": o.qty,
                              "text": f"{name}: qty books {b.qty:g} vs {o.qty:g}"})
            if o.rate and abs(b.rate - o.rate) > 0.5:
                diffs.append({"item": name, "field": "rate", "books": b.rate, "other": o.rate,
                              "text": f"{name}: rate books {b.rate:,.0f} vs {o.rate:,.0f}"})
        elif o:
            diffs.append({"item": name, "field": "missing_in_books", "books": 0, "other": o.qty,
                          "text": f"{name}: {o.qty:g} sent but not in the bill"})
    return diffs


def _reconcile_payments(ds: Dataset, lo: str, hi: str) -> tuple[list[dict], int]:
    book = [p for p in ds.payments if _is_book(p)]
    by_party: dict[str, list[Payment]] = defaultdict(list)
    for p in book:
        by_party[p.party_id].append(p)
    used: set[str] = set()
    keep, findings, matched = [], [], 0
    for p in ds.payments:
        if _is_book(p):
            keep.append(p)
            continue
        hit = None
        for b in by_party.get(p.party_id, []):
            if b.id not in used and b.direction == p.direction and _days(b.date, p.date) <= DATE_WINDOW_DAYS \
                    and abs(b.amount - p.amount) <= AMOUNT_TOLERANCE * b.amount:
                hit = b
                break
        if hit:
            used.add(hit.id)
            hit.provenance.extend(p.provenance[:2])
            matched += 1
            continue
        if p.direction == "in" and book and lo <= p.date <= hi:
            party = ds.parties[p.party_id].name
            p.flags.append("only_in_" + p.provenance[0].source)
            findings.append({"id": _fid("pay", p.id), "kind": "payment_not_in_books", "party_id": p.party_id, "party": party,
                             "date": p.date, "amount": p.amount, "doc_id": p.id,
                             "summary": f"{party} ne {p.date} ko Rs {p.amount:,.0f} bheje ({_source_name(p)}), lekin books "
                                        f"mein receipt nahi. Inka udhaar books mein zyada dikh raha hai.",
                             "proofs": _proofs(p.provenance)})
        keep.append(p)
    ds.payments = keep
    return findings, matched
