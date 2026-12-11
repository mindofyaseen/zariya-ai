""""Paisa Mila" meter and the 7-day cash forecast. Deterministic: every rupee is computed here, with the
list of what it is made of, so the owner can open any number and see its proof."""
from __future__ import annotations

from datetime import date, timedelta

from .store import Store

# Share of a customer's overdue amount we expect to come in within a week, by credit grade (conservative).
WEEKLY_COLLECT_RATE = {"A": 0.35, "B": 0.2, "C": 0.08, "D": 0.02}
DEFAULT_PROMISE_KEEP = 0.5


def _rs(n: float) -> str:
    return f"Rs {n:,.0f}"


def money_found(st: Store, tenant: str, insights: dict | None) -> dict:
    """What Zariya found or brought back for this business (only from its own data)."""
    ins = insights or {}
    rec = ins.get("summary", {}).get("reconcile", {})
    fs = ins.get("findings", [])
    decisions = {d["finding"]: d for d in st.query(tenant, "FINDING#", limit=2000)}
    leakage = [f for f in fs if f["kind"] == "leakage"]
    unbilled = round(sum(f["amount"] for f in leakage), 2)
    billed_now = round(sum(f["amount"] for f in leakage if decisions.get(f["id"], {}).get("decision") == "bill"), 2)
    pay_missing = round(sum(f["amount"] for f in fs if f["kind"] == "payment_not_in_books"), 2)
    mismatches = [f for f in fs if f["kind"] == "mismatch"]
    mismatch_abs = round(sum(abs(f["amount"]) for f in mismatches), 2)
    overdue = round(ins.get("summary", {}).get("credit", {}).get("overdue", 0) or 0, 2)
    recs = st.query(tenant, "RECOVERY#", limit=2000)
    sent = [r for r in recs if r.get("status") == "sent"]
    reminded = {r["party_id"] for r in sent}
    first_sent = min((r.get("sent_on", "") for r in sent), default="")
    recovered = 0.0
    for p in st.query(tenant, "PROPOSAL#", limit=2000):
        o = p.get("object") or {}
        if p.get("status") == "approved" and p.get("kind") == "payment" and o.get("direction") == "in" \
                and o.get("party_id") in reminded and o.get("date", "") >= first_sent:
            recovered += float(o.get("amount", 0))
    recovered = round(recovered, 2)
    total = round(unbilled + pay_missing + mismatch_abs + recovered, 2)
    parts = [
        {"key": "unbilled_leakage", "label": "Maal gaya, bill nahi bana (Leakage Finder)", "amount": unbilled,
         "count": len(leakage), "proof": "findings.leakage"},
        {"key": "payments_not_in_books", "label": "Paisa aaya, books mein receipt nahi", "amount": pay_missing,
         "count": sum(1 for f in fs if f["kind"] == "payment_not_in_books"), "proof": "findings.payment_not_in_books"},
        {"key": "mismatch_value", "label": "Galti Pakar: sources mein farq (absolute)", "amount": mismatch_abs,
         "count": len(mismatches), "proof": "findings.mismatch"},
        {"key": "recovered_after_reminders", "label": "Reminder ke baad wasool hua", "amount": recovered,
         "count": len(reminded), "proof": "recovery"},
    ]
    return {"total": total, "display": _rs(total), "parts": parts, "billed_from_leakage": billed_now,
            "overdue_udhaar": overdue, "as_of": ins.get("as_of"),
            "note": "Sab raqam aap ke apne data se code mein nikali gayi hai; har hissa apne proof ke saath khulta hai."}


def cash_forecast(st: Store, tenant: str, insights: dict | None, days: int = 7, today: str | None = None) -> dict:
    """Expected collections per day for the next `days` days.
    - a pending promise counts on its due day, weighted by that customer's own promise-keeping record;
    - other overdue money is spread over the week by credit grade (A pays, D rarely does).
    Every line says why it is there. Best case = all promises kept; worst case = only A/B promises."""
    ins = insights or {}
    days = max(1, min(30, int(days)))
    today = today or (ins.get("as_of") and (date.fromisoformat(ins["as_of"]) + timedelta(days=1)).isoformat()) or date.today().isoformat()
    t0 = date.fromisoformat(today)
    window = [(t0 + timedelta(days=i)).isoformat() for i in range(days)]
    per_day = {d: {"date": d, "expected": 0.0, "lines": []} for d in window}
    promised_parties: set[str] = set()
    best = worst = 0.0

    def keep_rate(c: dict) -> float:
        pr = c.get("promises", {})
        k, b = pr.get("kept", 0), pr.get("broken", 0)
        return round((k + 1) / (k + b + 2), 2) if (k + b) else DEFAULT_PROMISE_KEEP

    promises = []
    for c in ins.get("credit", []):
        for p in c.get("promise_log", []):
            if p.get("status") == "pending":
                promises.append((c, p))
    for r in st.query(tenant, "RECOVERY#", limit=2000):
        p = r.get("reply_promise")
        if p and p.get("status") == "pending":
            c = next((x for x in ins.get("credit", []) if x["party_id"] == r["party_id"]), {"party_id": r["party_id"], "party": r["party"],
                                                                                            "outstanding": r.get("outstanding", 0), "grade": r.get("grade")})
            promises.append((c, p))
    for c, p in promises:
        due = p["due"] if p["due"] >= today else today
        if due not in per_day:
            continue
        amt = float(p.get("amount") or min(c.get("outstanding", 0), c.get("overdue", 0) or c.get("outstanding", 0)))
        if amt <= 0:
            continue
        rate = keep_rate(c)
        exp = round(amt * rate, 2)
        per_day[due]["expected"] += exp
        per_day[due]["lines"].append({"party": c["party"], "amount": exp, "why": f"waada {p['due']} ({_rs(amt)}), "
                                      f"is customer ke waade {rate:.0%} poore hote hain"})
        promised_parties.add(c["party_id"])
        best += amt
        if c.get("grade") in ("A", "B"):
            worst += amt
    for c in ins.get("credit", []):
        if c["party_id"] in promised_parties or not c.get("overdue"):
            continue
        rate = WEEKLY_COLLECT_RATE.get(c.get("grade") or "D", 0.02) * days / 7
        exp = round(c["overdue"] * min(rate, 0.9), 2)
        if exp < 1:
            continue
        share = round(exp / len(window), 2)
        for d in window:
            per_day[d]["expected"] += share
        per_day[window[0]]["lines"].append({"party": c["party"], "amount": exp,
                                            "why": f"grade {c.get('grade')} customer, {_rs(c['overdue'])} overdue; "
                                                   f"is grade se hafte mein ~{WEEKLY_COLLECT_RATE.get(c.get('grade') or 'D', 0.02):.0%} aata hai"})
    rows = []
    for d in window:
        r = per_day[d]
        r["expected"] = round(r["expected"], 2)
        r["lines"] = sorted(r["lines"], key=lambda x: -x["amount"])[:8]
        rows.append(r)
    total = round(sum(r["expected"] for r in rows), 2)
    return {"from": window[0], "to": window[-1], "days": rows, "expected_total": total, "display": _rs(total),
            "best_case_promises": round(best, 2), "worst_case_promises": round(worst, 2),
            "chart": {"type": "bar", "labels": window, "values": [r["expected"] for r in rows], "unit": "PKR"},
            "method": "promises x customer's own keep-rate + overdue x weekly collection rate by credit grade"}
