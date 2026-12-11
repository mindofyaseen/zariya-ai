"""Subah ki report: the owner's 8:00 PKT briefing. Every number is computed here from the latest
migration insights and the live approval queues; the text is a template (no LLM), Roman Urdu.

Sent to the OWNER (not a customer), so it needs no per-message approval; it still goes through the
channel abstraction and is audited. EventBridge Scheduler triggers it daily; the UI has "preview now"."""
from __future__ import annotations

import time
from datetime import date, timedelta

from .store import Store, new_id


def _rs(n: float) -> str:
    return f"Rs {n:,.0f}"


def build(store: Store, tenant: str, insights: dict | None, business: str, today: str | None = None) -> dict:
    ins = insights or {}
    daily = ins.get("daily", {})
    # "today" for a migrated dataset is the day after the last day in the data; otherwise the real date
    today = today or (ins.get("as_of") and (date.fromisoformat(ins["as_of"]) + timedelta(days=1)).isoformat()) or date.today().isoformat()
    yday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    y = daily.get(yday, {"sales": 0, "cash_in": 0, "invoices": 0})
    week = [daily.get((date.fromisoformat(yday) - timedelta(days=i)).isoformat(), {}).get("sales", 0) for i in range(1, 8)]
    avg7 = sum(week) / 7 if week else 0
    credit = ins.get("credit", [])
    top = sorted(credit, key=lambda c: -c["outstanding"])[:5]
    due_today = [(c["party"], p) for c in credit for p in c.get("promise_log", [])
                 if p["status"] == "pending" and p["due"] in (today, yday)]
    recs = store.query(tenant, "RECOVERY#", limit=500)
    due_today += [(r["party"], r["reply_promise"]) for r in recs
                  if r.get("reply_promise") and r["reply_promise"]["status"] == "pending" and r["reply_promise"]["due"] == today]
    fs = ins.get("summary", {}).get("findings", {})
    rec = ins.get("summary", {}).get("reconcile", {})
    pending = [p for p in store.query(tenant, "PROPOSAL#", limit=200) if p.get("status") == "pending"]
    drafts = [r for r in recs if r["status"] == "draft"]
    trend = ""
    if avg7:
        ch = (y["sales"] - avg7) / avg7
        trend = f" ({'+' if ch >= 0 else ''}{ch:.0%} vs pichle 7 din ki average)"
    lines = [f"Subah bakhair! {business} — {today} ki report",
             f"• Kal ki sale: {_rs(y['sales'])} ({y['invoices']} bill){trend}",
             f"• Kal cash/online wasooli: {_rs(y['cash_in'])}",
             "• Sab se zyada udhaar: " + "; ".join(f"{c['party']} {_rs(c['outstanding'])}" for c in top[:3])]
    if due_today:
        lines.append(f"• Aaj {len(due_today)} waade due hain: " + "; ".join(
            f"{n}{' ' + _rs(p['amount']) if p.get('amount') else ''}" for n, p in due_today[:4]))
    if fs.get("leakage"):
        lines.append(f"• Leakage: {fs['leakage']} deliveries WhatsApp mein hain magar books mein bill nahi "
                     f"({_rs(rec.get('leakage_amount', 0))})")
    if fs.get("mismatch"):
        lines.append(f"• Galti Pakar: {fs['mismatch']} entries mein chat aur books ke numbers alag hain")
    if pending or drafts:
        lines.append(f"• Aap ki approval ka intezar: {len(pending)} entries, {len(drafts)} reminder drafts")
    lines.append("Zariya AI · sab numbers aap ke data se, code mein hisaab")
    return {"date": today, "for_day": yday, "text": "\n".join(lines),
            "numbers": {"sales": y["sales"], "cash_in": y["cash_in"], "invoices": y["invoices"], "avg7_sales": round(avg7, 2),
                        "top_udhaar": [{"party": c["party"], "outstanding": c["outstanding"]} for c in top],
                        "promises_due": len(due_today), "leakage": fs.get("leakage", 0), "mismatch": fs.get("mismatch", 0),
                        "pending_approvals": len(pending), "recovery_drafts": len(drafts)}}


def send(store: Store, tenant: str, report: dict, actor: str = "scheduler") -> dict:
    """Deliver to the owner's own inbox (whatsapp-sim). Owner-only content: no customer is messaged."""
    mid = new_id("M")
    msg = {"id": mid, "channel": "whatsapp-sim", "to": {"name": "owner"}, "text": report["text"], "kind": "morning_report",
           "status": "delivered (simulated)", "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    store.put(tenant, f"OUTBOX#{mid}", msg)
    store.put(tenant, "REPORT#latest", report | {"message_id": mid})
    store.audit(tenant, actor, "report.morning_sent", {"date": report["date"], "message": mid})
    return msg
