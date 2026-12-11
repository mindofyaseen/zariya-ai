"""Udhaar Recovery Agent.

overdue customers (credit score) -> polite Roman Urdu reminder drafts -> the owner approves EACH one ->
sent through a channel (in-app WhatsApp outbox for now) -> the customer's reply is read for a promise
("Friday ko dunga") -> the promise is tracked -> a follow-up draft when it is missed.

Drafts are templates filled with numbers computed in code, so the amount in a reminder is always the
amount in the books. The agent never sends anything by itself; every step is audited.
"""
from __future__ import annotations

import time
from datetime import date, timedelta

from .channels import channel
from .parsers.client_chat import promise_due
from .store import Store, new_id

MAX_NEW_DRAFTS = 25
GRACE_DAYS = 1


def _rs(n: float) -> str:
    return f"Rs {n:,.0f}"


def _first_name(name: str) -> str:
    return name.split()[0] if name else ""


def reminder_text(c: dict, business: str, kind: str = "reminder", promise: dict | None = None) -> str:
    name = _first_name(c["party"])
    if kind == "followup" and promise:
        amt = f"{_rs(promise['amount'])} " if promise.get("amount") else ""
        return (f"Assalam o Alaikum {name} bhai. Aap ne {promise['said_on']} ko {amt}payment ka waada kiya tha "
                f"({promise['due']} tak). Abhi tak hamare record mein nahi aayi. Aap ka total baqaya {_rs(c['outstanding'])} hai. "
                f"Meherbani kar ke aaj ya kal tak arrange kar dein, ya bata dein kab tak ho jayegi. Shukriya. — {business}")
    days = c.get("oldest_overdue_days") or 0
    tone = "" if days < 45 else " Kafi waqt ho gaya hai, is liye yaad dihani kar rahe hain."
    return (f"Assalam o Alaikum {name} bhai, umeed hai khairiyat se hain. Aap ke khaate mein {_rs(c['outstanding'])} baqaya hai, "
            f"jis mein se {_rs(c['overdue'])} {days} din se zyada purana hai.{tone} "
            f"Meherbani kar ke payment kar dein ya bata dein kab tak ho jayegi. Shukriya. — {business}")


def generate_drafts(store: Store, tenant: str, insights: dict, business: str, today: str | None = None,
                    limit: int = MAX_NEW_DRAFTS) -> list[dict]:
    """New drafts for the most overdue customers and for missed promises. Skips customers who already have
    an open draft or a reminder in the last 3 days."""
    today = today or insights.get("as_of") or date.today().isoformat()
    existing = store.query(tenant, "RECOVERY#", limit=1000)
    recent = {r["party_id"] for r in existing if r["status"] == "draft" or
              (r["status"] == "sent" and r.get("sent_on", "") >= (date.fromisoformat(today) - timedelta(days=3)).isoformat())}
    by_party = {c["party_id"]: c for c in insights.get("credit", [])}
    paid_after: dict[str, list] = {}  # payments approved through daily sync after the migration
    for p in store.query(tenant, "PROPOSAL#", limit=1000):
        if p.get("status") == "approved" and p.get("kind") == "payment" and p["object"].get("direction") == "in":
            paid_after.setdefault(p["object"]["party_id"], []).append((p["object"]["date"], p["object"]["amount"]))
    out: list[dict] = []

    def add(c: dict, kind: str, promise: dict | None = None):
        rid = new_id("R")
        r = {"id": rid, "status": "draft", "kind": kind, "party_id": c["party_id"], "party": c["party"], "phone": c.get("phone"),
             "grade": c.get("grade"), "score": c.get("score"), "outstanding": c["outstanding"], "overdue": c["overdue"],
             "days": c.get("oldest_overdue_days"), "promise": promise, "text": reminder_text(c, business, kind, promise),
             "why": ([f"waada toota: {promise['said_on']} → {promise['due']}"] if promise else []) +
                    [x["text"] for x in c.get("reasons", []) if x["points"] < 0][:3],
             "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        store.put(tenant, f"RECOVERY#{rid}", r)
        recent.add(c["party_id"])
        out.append(r)

    # 1) promises made in reply to our reminders that are now missed
    for r in existing:
        p = r.get("reply_promise")
        if r["status"] == "sent" and p and p["status"] == "pending" and \
                date.fromisoformat(p["due"]) + timedelta(days=GRACE_DAYS) < date.fromisoformat(today):
            paid = sum(a for d, a in paid_after.get(r["party_id"], []) if d >= p["said_on"])
            p["status"] = "kept" if paid and paid >= 0.8 * (p.get("amount") or 1) else "broken"
            store.put(tenant, f"RECOVERY#{r['id']}", r)
            if p["status"] == "broken" and r["party_id"] not in recent and r["party_id"] in by_party and len(out) < limit:
                add(by_party[r["party_id"]], "followup", p)
    # 2) promises from the chat history that were broken
    for c in insights.get("credit", []):
        if len(out) >= limit:
            break
        broken = [p for p in c.get("promise_log", []) if p["status"] == "broken"]
        if broken and c["overdue"] > 0 and c["party_id"] not in recent:
            add(c, "followup", broken[-1])
    # 3) the most overdue customers (credit list is sorted by overdue amount)
    for c in insights.get("credit", []):
        if len(out) >= limit:
            break
        if c["overdue"] > 0 and c["party_id"] not in recent and c.get("grade") in ("C", "D", "B"):
            add(c, "reminder")
    if out:
        store.audit(tenant, "recovery-agent", "recovery.drafts_created", {"count": len(out)})
    return out


def decide(store: Store, tenant: str, rid: str, decision: str, actor: str, text: str | None = None) -> dict:
    """approve -> sent through the channel (the approval id travels with the message); reject -> closed.
    The owner may edit the text before approving; the edit is audited."""
    r = store.get(tenant, f"RECOVERY#{rid}")
    if not r or r["status"] != "draft":
        raise PermissionError(f"conflict: this reminder is already {r['status']}" if r else "draft not found")
    if decision == "reject":
        r |= {"status": "rejected", "decided_by": actor}
        if not store.transition(tenant, f"RECOVERY#{rid}", "draft", r):
            raise PermissionError("conflict: someone else decided this reminder at the same moment")
        store.audit(tenant, actor, "recovery.reject", {"draft": rid, "party": r["party"]})
        return r
    if decision != "approve":
        raise ValueError("decision must be approve or reject")
    edited = bool(text and text.strip() and text.strip() != r["text"])
    if edited:
        r["text_before"], r["text"] = r["text"], text.strip()[:1500]
    if not store.transition(tenant, f"RECOVERY#{rid}", "draft", r | {"status": "sending", "claimed_by": actor}):
        raise PermissionError("conflict: someone else is sending this reminder right now")  # never sent twice
    approval = new_id("A")
    store.audit(tenant, actor, "recovery.approve", {"draft": rid, "approval": approval, "party": r["party"], "amount": r["outstanding"],
                                                     "edited": edited})
    msg = channel("whatsapp-sim").send(store, tenant, {"party_id": r["party_id"], "name": r["party"], "phone": r.get("phone")},
                                       r["text"], approval_id=approval, actor=actor)
    r |= {"status": "sent", "approval_id": approval, "message_id": msg["id"], "channel": msg["channel"], "decided_by": actor,
          "sent_at": msg["at"], "sent_on": msg["at"][:10], "edited": edited}
    store.put(tenant, f"RECOVERY#{rid}", r)
    return r


def record_reply(store: Store, tenant: str, rid: str, text: str, actor: str, today: str | None = None) -> dict:
    """The customer's reply (simulated in the demo). A promise is read by rules and tracked."""
    r = store.get(tenant, f"RECOVERY#{rid}")
    if not r or r["status"] != "sent":
        raise ValueError("reply needs a sent reminder")
    today = today or date.today().isoformat()
    due = promise_due(today, text)
    import re
    from .cleaning.normalize import parse_number
    m = re.search(r"\d[\d,]*(?:\.\d+)?(?:\s*k\b)?", text)
    r["reply"] = {"text": text[:500], "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if due:
        r["reply_promise"] = {"said_on": today, "due": due, "amount": parse_number(m.group(0)) if m else None,
                              "status": "pending", "raw": text[:200]}
    store.put(tenant, f"RECOVERY#{rid}", r)
    store.audit(tenant, actor, "recovery.reply", {"draft": rid, "promise_due": due})
    return r
