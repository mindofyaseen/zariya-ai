"""Udhaar risk alert: before a new credit sale is proposed, check the customer's credit record.

It never blocks a sale (that is the owner's call). It attaches a warning to the proposal, and approving a
"warn" proposal needs an explicit acknowledgement (`ack_risk`), which is audited."""
from __future__ import annotations

from .cleaning.normalize import name_similarity


def _rs(n: float) -> str:
    return f"Rs {n:,.0f}"


def find_customer(insights: dict | None, party_id: str | None = None, name: str | None = None) -> dict | None:
    credit = (insights or {}).get("credit", [])
    if party_id:
        hit = next((c for c in credit if c["party_id"] == party_id), None)
        if hit:
            return hit
    if name:
        scored = sorted(((name_similarity(name, c["party"]), c) for c in credit), key=lambda x: -x[0])
        if scored and scored[0][0] >= 0.75:
            return scored[0][1]
    return None


def check_credit_sale(insights: dict | None, *, party_id: str | None, name: str | None, new_credit: float,
                      settings: dict | None = None) -> dict:
    """level: ok | info | warn. `new_credit` is the part of the sale not paid in cash."""
    settings = settings or {}
    if not settings.get("risk_alerts", True) or new_credit <= 0:
        return {"level": "ok", "reasons": []}
    c = find_customer(insights, party_id, name)
    if not c:
        return {"level": "info", "reasons": ["Naya customer: is ka koi credit record nahi. Pehli dafa udhaar soch samajh kar dein."],
                "grade": None}
    reasons, level = [], "ok"
    exposure = round(c["outstanding"] + new_credit, 2)
    if c["grade"] in ("C", "D"):
        level = "warn"
        reasons.append(f"Credit grade {c['grade']} (score {c['score']}/100)")
    if c.get("overdue", 0) > 0 and (c.get("oldest_overdue_days") or 0) > 30:
        level = "warn"
        reasons.append(f"{_rs(c['overdue'])} overdue, sab se purana {c['oldest_overdue_days']} din ka")
    if c.get("promises", {}).get("broken"):
        level = "warn"
        reasons.append(f"{c['promises']['broken']} waade toote")
    if c.get("credit_limit") and exposure > c["credit_limit"]:
        level = "warn"
        reasons.append(f"Is sale ke baad udhaar {_rs(exposure)} hoga, limit {_rs(c['credit_limit'])} se zyada")
    if level == "ok" and c["grade"] == "B":
        level = "info"
        reasons.append("Grade B: theek hai, lekin payment par nazar rakhein")
    msg = (f"{c['party']} ko naya udhaar {_rs(new_credit)}: pehle se {_rs(c['outstanding'])} baqaya hai. " + "; ".join(reasons) +
           (". Phir bhi udhaar dena hai?" if level == "warn" else "")) if reasons else ""
    return {"level": level, "grade": c["grade"], "score": c["score"], "outstanding": c["outstanding"], "overdue": c["overdue"],
            "exposure_after": exposure, "reasons": reasons, "message": msg, "as_of": c.get("as_of")}
