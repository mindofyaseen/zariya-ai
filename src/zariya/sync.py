"""Daily Sync agent: one WhatsApp message / parchi photo / transcribed voice note -> canonical
event -> proposal -> (owner approves) -> ERP record. Shadow mode by default: nothing is written
to the ERP without approval. A trust score tracks how often proposals are approved unchanged.
Money movements (payments) ALWAYS need explicit approval, whatever the trust score."""
from __future__ import annotations

import copy
import time
from typing import Any

from .adapters.base import ERPAdapter, ErpRef
from .canonical import Dataset, Party, PurchaseDoc, SalesDoc
from .extract.events import llm_extract, rule_extract, validate_events, events_to_dataset
from .store import Store, new_id

AUTOPILOT_MIN_TRUST, AUTOPILOT_MIN_DECISIONS, AUTOPILOT_MIN_CONF = 0.9, 20, 0.85


def _fmt(n: float) -> str:
    return f"{n:,.0f}"


def _diff(before: Dataset, after: Dataset) -> dict[str, list]:
    return {"sales": after.sales[len(before.sales):], "purchases": after.purchases[len(before.purchases):],
            "payments": after.payments[len(before.payments):], "stock": after.stock[len(before.stock):],
            "new_parties": [p for k, p in after.parties.items() if k not in before.parties],
            "new_items": [i for k, i in after.items.items() if k not in before.items]}


def summarize(kind: str, obj: Any, ds: Dataset) -> str:
    """Roman Urdu one-liner. Numbers come from code, not from the model."""
    if kind in ("sale", "purchase"):
        party = ds.parties[obj.party_id].name
        lines = ", ".join(f"{l.qty:g} {l.uom} {ds.items[l.item_id].name} @ {_fmt(l.rate)}" for l in obj.lines)
        credit = obj.total - obj.paid
        tail = f"Cash mila {_fmt(obj.paid)}, udhaar {_fmt(credit)}." if kind == "sale" and obj.paid else (f"Poora udhaar." if kind == "sale" else "")
        verb = "ko becha" if kind == "sale" else "se khareeda"
        return f"{party} {verb}: {lines}. Total Rs {_fmt(obj.total)}. {tail}".strip()
    if kind == "payment":
        party = ds.parties[obj.party_id].name
        return f"{party} {'se Rs ' + _fmt(obj.amount) + ' wasool hue (jama)' if obj.direction == 'in' else 'ko Rs ' + _fmt(obj.amount) + ' diye'}."
    if kind == "stock":
        return f"Stock count: {ds.items[obj.item_id].name} = {obj.qty:g} {obj.uom}."
    return kind


def fingerprint(kind: str, obj: dict, lines: list[dict]) -> str:
    """Same party, same day, same amount/items = probably the same entry sent twice."""
    import hashlib
    core = [kind, obj.get("party_id") or obj.get("item_id"), obj.get("date"), round(float(obj.get("amount") or 0), 2),
            sorted((l["item_id"], round(l["qty"], 3), round(l["rate"], 2)) for l in lines)]
    return hashlib.sha1(repr(core).encode()).hexdigest()[:12]


def annotate(store: Store, tenant: str, p: dict, *, insights: dict | None = None, settings: dict | None = None) -> dict:
    """Conflict and risk checks on a new proposal (nothing is blocked; the owner sees why and decides):
    - duplicate_of: an open or approved proposal with the same fingerprint (sent twice / two staff, same sale);
    - risk: udhaar risk alert for a credit sale to a C/D customer;
    - high_value: above the business's approval threshold (never auto-approved)."""
    settings = settings or {}
    if p.get("kind") in ("sale", "purchase", "payment", "stock"):
        p["fingerprint"] = fingerprint(p["kind"], p["object"], p.get("lines", []))
        for q in store.query(tenant, "PROPOSAL#", limit=300):
            if q.get("id") != p["id"] and q.get("fingerprint") == p["fingerprint"] and q.get("status") in ("pending", "approving", "approved"):
                p["duplicate_of"] = q["id"]
                p.setdefault("checks", []).append({"kind": "duplicate", "level": "warn",
                                                   "text": f"Yehi entry pehle bhi aa chuki hai ({q.get('sender')}, {q.get('status')}). Do baar to nahi?"})
                break
    total = 0.0
    if p.get("kind") in ("sale", "purchase"):
        total = sum(l["qty"] * l["rate"] for l in p.get("lines", []))
    elif p.get("kind") == "payment":
        total = float(p["object"].get("amount") or 0)
    if total > float(settings.get("approval_threshold", 100000)):
        p["high_value"] = True
        p.setdefault("checks", []).append({"kind": "high_value", "level": "warn",
                                           "text": f"Bari raqam: Rs {total:,.0f} (aap ki limit Rs {float(settings.get('approval_threshold', 100000)):,.0f})"})
    if p.get("kind") == "sale":
        from .risk import check_credit_sale
        credit = round(total - float(p["object"].get("paid") or 0), 2)
        r = check_credit_sale(insights, party_id=p["object"].get("party_id"), name=(p.get("party") or {}).get("name"),
                              new_credit=credit, settings=settings)
        if r["level"] != "ok":
            p["risk_alert"] = r
            p.setdefault("checks", []).append({"kind": "credit_risk", "level": r["level"], "text": r.get("message") or "; ".join(r["reasons"])})
    p["needs_confirm"] = any(c["level"] == "warn" for c in p.get("checks", []))
    return p


def propose(store: Store, tenant: str, master: Dataset, *, text: str | None = None, sender: str = "owner",
            channel: str = "whatsapp", photo_events: list[dict] | None = None, photo_name: str = "",
            transcript: list[str] | None = None, use_llm: bool = True, insights: dict | None = None,
            settings: dict | None = None) -> list[dict]:
    """Turn one inbound message into pending proposals (stored). Does not touch the ERP."""
    before = copy.deepcopy(master)
    work = copy.deepcopy(master)
    today = time.strftime("%Y-%m-%d")
    if photo_events is not None:
        events = validate_events(photo_events)
        lookup = {i + 1: (today, t) for i, t in enumerate(transcript or [])}
        events_to_dataset(events, lookup, "photo" if channel == "photo" else "message", photo_name, work, default_date=today)
        raw = "\n".join(transcript or [])
    else:
        lines = [(1, f"{sender}: {text}")]
        events = []
        if use_llm:
            try:
                events = llm_extract(lines, f"Single {channel} message to the shop owner from '{sender}'. Today is {today}.")
            except Exception:
                events = []
        if not events:
            events = rule_extract([(1, text or "")])
        for e in events:
            if not e.get("party") and sender != "owner":
                e["party"] = sender
        events_to_dataset(events, {1: (today, f"{sender}: {text}")}, channel, f"{channel}:{sender}", work, default_date=today)
        raw = text or ""
    d = _diff(before, work)
    proposals = []
    conf = min([e.get("confidence", 0.5) for e in events] or [0.5])
    for kind, objs in (("sale", d["sales"]), ("purchase", d["purchases"]), ("payment", d["payments"]), ("stock", d["stock"])):
        for o in objs:
            pid = new_id("P")
            party_id = getattr(o, "party_id", None)
            p = {"id": pid, "status": "pending", "kind": kind, "channel": channel, "sender": sender, "raw": raw[:1000],
                 "summary": summarize(kind, o, work), "confidence": round(conf, 2), "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                 "risk": "money" if kind == "payment" else ("new_party" if party_id and party_id in {x.id for x in d["new_parties"]} else "normal"),
                 "new_party": party_id in {x.id for x in d["new_parties"]} if party_id else False,
                 "object": {k: v for k, v in o.__dict__.items() if k not in ("lines", "provenance")} | {"provenance": [pv.__dict__ for pv in o.provenance]},
                 "lines": [l.__dict__ for l in getattr(o, "lines", [])],
                 "party": work.parties[party_id].__dict__ | {"provenance": []} if party_id else None,
                 "items": {l.item_id: work.items[l.item_id].__dict__ | {"provenance": []} for l in getattr(o, "lines", [])},
                 "cites": [pv.cite() for pv in o.provenance]}
            annotate(store, tenant, p, insights=insights, settings=settings)
            store.put(tenant, f"PROPOSAL#{pid}", p)
            proposals.append(p)
    if not proposals:
        store.put(tenant, f"PROPOSAL#{new_id('P')}", {"id": "-", "status": "ignored", "kind": "none", "raw": raw[:500], "sender": sender,
                                                     "summary": "Is message mein koi len-den nahi mila (no transaction found)."})
    return proposals


def proposal_from_doc(store: Store, tenant: str, ds: Dataset, kind: str, o: Any, *, raw: str, channel: str,
                      sender: str, reason: str = "") -> dict:
    """A pending proposal for a document the system already holds (e.g. a WhatsApp-only delivery found by
    the Leakage Finder). Same approval path as a new message: nothing is written until the owner approves."""
    pid = new_id("P")
    p = {"id": pid, "status": "pending", "kind": kind, "channel": channel, "sender": sender, "raw": raw[:1000],
         "summary": summarize(kind, o, ds) + (f" ({reason})" if reason else ""), "confidence": 0.9,
         "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
         "risk": "money" if kind == "payment" else "normal", "new_party": False,
         "object": {k: v for k, v in o.__dict__.items() if k not in ("lines", "provenance")} | {"provenance": [pv.__dict__ for pv in o.provenance]},
         "lines": [l.__dict__ for l in getattr(o, "lines", [])],
         "party": ds.parties[o.party_id].__dict__ | {"provenance": []},
         "items": {l.item_id: ds.items[l.item_id].__dict__ | {"provenance": []} for l in getattr(o, "lines", [])},
         "cites": [pv.cite() for pv in o.provenance]}
    store.put(tenant, f"PROPOSAL#{pid}", p)
    return p


def trust(store: Store, tenant: str) -> dict:
    t = store.get(tenant, "TRUST") or {"approved": 0, "edited": 0, "rejected": 0}
    n = t["approved"] + t["edited"] + t["rejected"]
    score = round(t["approved"] / n, 2) if n else 0.0
    t |= {"decisions": n, "score": score,
          "autopilot_eligible": n >= AUTOPILOT_MIN_DECISIONS and score >= AUTOPILOT_MIN_TRUST}
    return t


def _bump(store: Store, tenant: str, field: str) -> None:
    t = store.get(tenant, "TRUST") or {"approved": 0, "edited": 0, "rejected": 0}
    t[field] += 1
    store.put(tenant, "TRUST", t)


def decide(store: Store, tenant: str, pid: str, decision: str, actor: str, adapter: ERPAdapter | None = None,
           links: dict | None = None, edits: dict | None = None, confirm: bool = False) -> dict:
    """decision: approve | reject. approve writes to the ERP (live mode: stock moves too). Audited.

    Conflict safety: the proposal is first *claimed* (pending -> approving) with a conditional write, so two
    people approving the same entry at once, or a double click, can never write it to the ERP twice. If the
    ERP write fails the claim is released (back to pending, with the error) so it can be retried."""
    from .context import add_usage
    sk = f"PROPOSAL#{pid}"
    p = store.get(tenant, sk)
    if not p or p["status"] != "pending":
        state = p["status"] if p else "missing"
        raise PermissionError(f"conflict: this entry is already {state}" if p else "proposal not found")
    if decision == "reject":
        p["status"] = "rejected"
        p |= {"decided_by": actor, "decided_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        if not store.transition(tenant, sk, "pending", p):
            raise PermissionError("conflict: someone else decided this entry at the same moment")
        _bump(store, tenant, "rejected")
        store.audit(tenant, actor, "sync.reject", {"proposal": pid, "summary": p["summary"]})
        return p
    if adapter is None:
        raise ValueError("approve needs an ERP")
    if p.get("needs_confirm") and not confirm:
        raise PermissionError("this entry has warnings (" + "; ".join(c["text"] for c in p.get("checks", []) if c["level"] == "warn")[:300]
                              + "): approve again with confirm=true")
    claimed = dict(p) | {"status": "approving", "claimed_by": actor}
    if not store.transition(tenant, sk, "pending", claimed):
        raise PermissionError("conflict: someone else is approving this entry right now")
    try:
        return _approve(store, tenant, p, actor, adapter, links if links is not None else {}, edits, confirm, add_usage)
    except Exception as e:
        p |= {"status": "pending", "last_error": str(e)[:300]}
        store.put(tenant, sk, p)
        raise


def _approve(store: Store, tenant: str, p: dict, actor: str, adapter: ERPAdapter, links: dict, edits: dict | None,
             confirm: bool, add_usage) -> dict:
    pid = p["id"]
    edited = bool(edits)
    before_total = sum(l["qty"] * l["rate"] for l in p["lines"]) if p["lines"] else float(p["object"].get("amount") or 0)
    obj = dict(p["object"])
    if edits:  # owner corrected qty/rate/amount: apply on the canonical object, never free text
        for k in ("amount", "paid"):
            if k in edits:
                obj[k] = float(edits[k])
        for i, l in enumerate(p["lines"]):
            for k in ("qty", "rate"):
                key = f"lines.{i}.{k}"
                if key in edits:
                    l[k] = float(edits[key])
            l["amount"] = round(l["qty"] * l["rate"], 2)
    from .canonical import DocLine, Item, Payment, Provenance, StockLevel
    prov = [Provenance(**pv) for pv in obj.get("provenance", [])]

    def party_ref() -> ErpRef:
        pd = p["party"]
        if pd["id"] in links:
            return ErpRef(**links[pd["id"]])
        party = Party(pd["name"], roles=pd["roles"], phone=pd.get("phone"), city=pd.get("city"), aliases=pd.get("aliases", []), provenance=prov)
        r = adapter.upsert_party(party)
        links[pd["id"]] = r.__dict__
        return r

    def item_refs() -> dict[str, ErpRef]:
        out = {}
        for iid, it in p["items"].items():
            if iid not in links:
                r = adapter.upsert_item(Item(it["name"], uom=it["uom"], sale_price=it.get("sale_price"), cost_price=it.get("cost_price"),
                                             aliases=it.get("aliases", []), provenance=prov))
                links[iid] = r.__dict__
            out[iid] = ErpRef(**links[iid])
        return out

    kind = p["kind"]
    if kind in ("sale", "purchase"):
        lines = [DocLine(l["item_id"], l["qty"], l["uom"], l["rate"]) for l in p["lines"]]
        cls = SalesDoc if kind == "sale" else PurchaseDoc
        doc = cls(obj["party_id"], obj["date"], lines, paid=obj.get("paid", 0), provenance=prov)
        ref = adapter.create_sale(doc, party_ref(), item_refs(), live=True) if kind == "sale" else adapter.create_purchase(doc, party_ref(), item_refs())
    elif kind == "payment":
        ref = adapter.record_payment(Payment(obj["party_id"], obj["date"], obj["amount"], obj["direction"], prov), party_ref())
    elif kind == "stock":
        it = item_refs()
        ref = adapter.set_stock(StockLevel(obj["item_id"], obj["qty"], obj["uom"], prov), it[obj["item_id"]])
    else:
        raise ValueError(kind)
    after_total = sum(l["qty"] * l["rate"] for l in p["lines"]) if p["lines"] else float(obj.get("amount") or 0)
    if edited:
        p["object"] = obj
    p |= {"status": "approved", "erp": adapter.key, "erp_ref": ref.__dict__, "edited": edited, "decided_by": actor,
          "decided_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "edit_delta": round(after_total - before_total, 2),
          "confirmed_warnings": bool(confirm and p.get("needs_confirm"))}
    p.pop("last_error", None)
    store.put(tenant, f"PROPOSAL#{pid}", p)
    add_usage("erp_writes", 1, tenant)
    add_usage("approvals", 1, tenant)
    _bump(store, tenant, "edited" if edited else "approved")
    store.audit(tenant, actor, "sync.approve.erp_write", {"proposal": pid, "erp": adapter.key, "erp_record": ref.url, "edited": edited,
                                                          "summary": p["summary"], "confirmed_warnings": p["confirmed_warnings"],
                                                          "checks": [c["kind"] for c in p.get("checks", [])]})
    return p
