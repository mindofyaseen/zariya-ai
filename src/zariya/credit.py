"""Credit score per customer: deterministic, explained, no LLM.

Inputs are the reconciled ledger (opening udhaar, sales, payments) and the payment promises
found in WhatsApp. Payments are applied to the oldest debt first (FIFO), which gives:
  - days to pay (amount-weighted), compared with the credit terms;
  - outstanding and overdue amounts, and the age of the oldest overdue debt;
  - promises kept / broken / pending;
  - use of the credit limit.
Each point lost is listed as a reason, so the owner can see why a customer got a grade.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from .canonical import Dataset

TERMS_DAYS = 15
PROMISE_GRACE_DAYS = 2


def _d(s: str) -> date:
    return date.fromisoformat(s)


def as_of_date(ds: Dataset) -> str:
    dates = [s.date for s in ds.sales] + [p.date for p in ds.payments] + [o.date for o in ds.openings]
    return max(dates) if dates else date.today().isoformat()


def ledger(ds: Dataset) -> dict[str, dict]:
    """party_id -> {debits: [(date, amount, ref)], credits: [(date, amount, ref)]}"""
    led: dict[str, dict] = defaultdict(lambda: {"debits": [], "credits": []})
    for o in ds.openings:
        led[o.party_id]["debits"].append((o.date, o.amount, "opening"))
    for s in ds.sales:
        led[s.party_id]["debits"].append((s.date, s.total, s.id))
        if s.paid:
            led[s.party_id]["credits"].append((s.date, s.paid, s.id))
    for p in ds.payments:
        if p.direction == "in":
            led[p.party_id]["credits"].append((p.date, p.amount, p.id))
    return led


def score_customers(ds: Dataset, as_of: str | None = None, terms: int = TERMS_DAYS) -> list[dict]:
    as_of = as_of or as_of_date(ds)
    asof = _d(as_of)
    promises: dict[str, list] = defaultdict(list)
    for pr in ds.promises:
        promises[pr.party_id].append(pr)
    out = []
    for pid, l in ledger(ds).items():
        party = ds.parties.get(pid)
        if party is None or "customer" not in party.roles:
            continue
        debits = sorted([[d, a, r] for d, a, r in l["debits"] if a > 0])
        credits = sorted(l["credits"])
        paid_days_weighted, paid_amount = 0.0, 0.0
        q = [list(x) for x in debits]
        i = 0
        for cd, ca, _ in credits:
            left = ca
            while left > 0.005 and i < len(q):
                take = min(left, q[i][1])
                paid_days_weighted += take * max(0, (_d(cd) - _d(q[i][0])).days)
                paid_amount += take
                q[i][1] -= take
                left -= take
                if q[i][1] <= 0.005:
                    i += 1
        open_items = [(d, a) for d, a, _ in q[i:] if a > 0.005]
        outstanding = round(sum(a for _, a in open_items), 2)
        overdue_items = [(d, a) for d, a in open_items if (asof - _d(d)).days > terms]
        overdue = round(sum(a for _, a in overdue_items), 2)
        oldest = max(((asof - _d(d)).days for d, _ in overdue_items), default=0)
        avg_days = round(paid_days_weighted / paid_amount, 1) if paid_amount else None
        kept = broken = pending = 0
        promise_rows = []
        for pr in promises.get(pid, []):
            due = _d(pr.due)
            got = sum(a for d, a, _ in credits if _d(pr.said_on) <= _d(d) <= due.fromordinal(due.toordinal() + PROMISE_GRACE_DAYS))
            need = 0.8 * pr.amount if pr.amount else 1
            if got >= need:
                status = "kept"; kept += 1
            elif due.toordinal() + PROMISE_GRACE_DAYS < asof.toordinal():
                status = "broken"; broken += 1
            else:
                status = "pending"; pending += 1
            promise_rows.append({"said_on": pr.said_on, "due": pr.due, "amount": pr.amount, "status": status,
                                 "cite": pr.provenance[0].cite() if pr.provenance else "",
                                 "raw": pr.provenance[0].raw[:200] if pr.provenance else ""})
        score, reasons = 100.0, []
        if avg_days is not None and avg_days > terms:
            pen = min(30, (avg_days - terms) * 1.5)
            score -= pen
            reasons.append({"points": -round(pen), "text": f"Average {avg_days:g} din mein payment (terms {terms} din)"})
        elif avg_days is not None:
            reasons.append({"points": 0, "text": f"Average {avg_days:g} din mein payment, terms ke andar"})
        if outstanding > 0 and paid_amount == 0:
            score -= 10
            reasons.append({"points": -10, "text": "Is period mein koi payment nahi aayi"})
        if outstanding > 0 and overdue > 0:
            pen = 30 * overdue / outstanding
            score -= pen
            reasons.append({"points": -round(pen), "text": f"Rs {overdue:,.0f} overdue ({terms}+ din purana)"})
        if oldest > 30:
            score -= 10
            reasons.append({"points": -10, "text": f"Sab se purana baqaya {oldest} din ka"})
        if broken:
            pen = min(30, 10 * broken)
            score -= pen
            reasons.append({"points": -pen, "text": f"{broken} waada toota"})
        if kept:
            bonus = min(9, 3 * kept)
            score += bonus
            reasons.append({"points": bonus, "text": f"{kept} waada poora kiya"})
        util = round(outstanding / party.credit_limit, 2) if party.credit_limit else None
        if util is not None and util > 1:
            score -= 15
            reasons.append({"points": -15, "text": f"Credit limit Rs {party.credit_limit:,.0f} ka {util:.0%} use"})
        elif util is not None and util > 0.8:
            score -= 7
            reasons.append({"points": -7, "text": f"Credit limit ka {util:.0%} use"})
        score = max(0, min(100, round(score)))
        grade = "A" if score >= 80 else "B" if score >= 65 else "C" if score >= 45 else "D"
        out.append({"party_id": pid, "party": party.name, "phone": party.phone, "area": party.city,
                    "score": score, "grade": grade, "outstanding": outstanding, "overdue": overdue,
                    "oldest_overdue_days": oldest, "avg_days_to_pay": avg_days, "credit_limit": party.credit_limit,
                    "utilisation": util, "promises": {"kept": kept, "broken": broken, "pending": pending},
                    "promise_log": promise_rows, "reasons": reasons, "as_of": as_of})
    out.sort(key=lambda r: (-r["overdue"], -r["outstanding"]))
    return out


def summary(scores: list[dict]) -> dict:
    grades = {g: sum(1 for s in scores if s["grade"] == g) for g in "ABCD"}
    return {"customers": len(scores), "grades": grades,
            "outstanding": round(sum(s["outstanding"] for s in scores), 2),
            "overdue": round(sum(s["overdue"] for s in scores), 2),
            "broken_promises": sum(s["promises"]["broken"] for s in scores)}
