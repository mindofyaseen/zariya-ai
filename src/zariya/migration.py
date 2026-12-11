"""Migration engine: canonical Dataset -> plan (what will be created where) -> human approval
-> execute against one or more ERP adapters -> X-ray report with citations and ERP links.

The plan is pure data and is what the owner approves. Execution refuses to run without an
approval token that matches the plan hash (enforced in workflow/api layer too)."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any, Callable

from .adapters.base import ERPAdapter, ErpRef
from .canonical import Dataset
from .health import score_clean, score_raw

log = logging.getLogger(__name__)


PREVIEW_PER_OP = 40


def is_proposal(doc) -> bool:
    """A document seen only in WhatsApp / a parchi (no record in the books). It is a finding the owner
    confirms ("bill it" / "receipt it"); it is not written to the ERP by the bulk migration."""
    return any(f.startswith("only_in_") for f in getattr(doc, "flags", []))


def default_cutover(ds: Dataset) -> str | None:
    """First day of the latest month that has documents: the 'open period' carried into the ERP as documents."""
    dates = [s.date for s in ds.sales] + [p.date for p in ds.payments]
    return (max(dates)[:8] + "01") if dates else None


def apply_cutover(ds: Dataset, cutover: str | None) -> dict:
    """Cut-over migration (standard ERP go-live practice): master data + opening udhaar as of the cut-over date
    + stock + only the open period's documents. Older sales and payments fold into each customer's opening
    balance, computed here in code. WhatsApp-only documents are left out of the write plan (they are findings).
    Mutates ds and returns what was folded."""
    from .canonical import OpeningBalance, Provenance
    from datetime import date, timedelta
    proposals = {"sales": [s for s in ds.sales if is_proposal(s)], "payments": [p for p in ds.payments if is_proposal(p)]}
    ds.sales = [s for s in ds.sales if not is_proposal(s)]
    ds.payments = [p for p in ds.payments if not is_proposal(p)]
    out = {"cutover": cutover, "folded_sales": 0, "folded_payments": 0, "proposals_held": len(proposals["sales"]) + len(proposals["payments"])}
    held = Dataset(sales=proposals["sales"], payments=proposals["payments"])
    for d in proposals["sales"] + proposals["payments"]:
        held.parties[d.party_id] = ds.parties[d.party_id]
        for l in getattr(d, "lines", []):
            held.items[l.item_id] = ds.items[l.item_id]
    out["held"] = held.to_dict()  # popped by the caller and stored: the owner can turn a finding into a bill later
    if not cutover:
        return out
    as_of = (date.fromisoformat(cutover) - timedelta(days=1)).isoformat()
    bal: dict[str, float] = {}
    prov: dict[str, list] = {}
    for o in ds.openings:
        bal[o.party_id] = bal.get(o.party_id, 0.0) + o.amount
        prov.setdefault(o.party_id, []).extend(o.provenance[:1])
    keep_s = []
    for s in ds.sales:
        if s.date < cutover:
            bal[s.party_id] = bal.get(s.party_id, 0.0) + s.total - (s.paid or 0)
            out["folded_sales"] += 1
        else:
            keep_s.append(s)
    keep_p = []
    for p in ds.payments:
        if p.date < cutover and p.direction == "in":
            bal[p.party_id] = bal.get(p.party_id, 0.0) - p.amount
            out["folded_payments"] += 1
        else:
            keep_p.append(p)
    ds.sales, ds.payments = keep_s, keep_p
    calc = Provenance("computed", "cut-over", as_of, f"opening udhaar = sheet opening + sales - payments before {cutover}", 1.0)
    ds.openings = [OpeningBalance(pid, round(a, 2), as_of, prov.get(pid, [])[:1] + [calc])
                   for pid, a in bal.items() if round(a, 2) > 0]
    credit = sum(-a for a in bal.values() if a < -0.005)
    if credit:
        ds.warnings.append(f"{sum(1 for a in bal.values() if a < -0.005)} customers paid more than they owed "
                           f"(Rs {credit:,.0f} advance); not written as opening udhaar, please review")
    out["opening_total"] = round(sum(o.amount for o in ds.openings), 2)
    return out


def unique_ids(ds: Dataset) -> int:
    """Document ids are content hashes, so two identical entries (same party, day, amount) share one id.
    They can be two real payments, so both are kept: the second gets a suffix and a warning for the owner.
    Idempotent: run it before the dataset is saved, so ids stay stable across resumed chunks."""
    seen: set[str] = set()
    n = 0
    for doc in list(ds.sales) + list(ds.purchases) + list(ds.payments):
        base, k = doc.id, 1
        while doc.id in seen:
            k += 1
            doc.id = f"{base}-{k}"
        if k > 1:
            n += 1
            label = ds.parties[doc.party_id].name if doc.party_id in ds.parties else doc.party_id
            ds.warnings.append(f"Same entry twice: {label} {doc.date} (kept both, please check it is not a duplicate)")
        seen.add(doc.id)
    return n


def build_plan(ds: Dataset, erps: list[ERPAdapter | str], cutover: dict | None = None) -> dict:
    keys = [e if isinstance(e, str) else e.key for e in erps]
    unique_ids(ds)
    ops: list[dict] = []
    for p in ds.parties.values():
        ops.append({"op": "upsert_party", "id": p.id, "label": f"{'/'.join(p.roles)}: {p.name}", "cites": _cites(p.provenance)})
    for i in ds.items.values():
        ops.append({"op": "upsert_item", "id": i.id, "label": f"item: {i.name} ({i.uom}, Rs {i.sale_price or 0:g})", "cites": _cites(i.provenance)})
    for s in {s.item_id: s for s in ds.stock}.values():  # one count per item (the latest row wins)
        ops.append({"op": "set_stock", "id": f"stock:{s.item_id}", "label": f"stock: {ds.items[s.item_id].name} = {s.qty:g} {s.uom}", "cites": _cites(s.provenance)})
    for o in ds.openings:
        ops.append({"op": "set_opening", "id": f"opening:{o.party_id}", "label": f"opening udhaar: {ds.parties[o.party_id].name} Rs {o.amount:,.0f}", "cites": _cites(o.provenance)})
    for s in sorted(ds.sales, key=lambda x: x.date):
        ops.append({"op": "create_sale", "id": s.id, "label": f"sale {s.date}: {ds.parties[s.party_id].name} Rs {s.total:,.0f} (paid {s.paid:,.0f})", "cites": _cites(s.provenance)})
    for p in sorted(ds.purchases, key=lambda x: x.date):
        ops.append({"op": "create_purchase", "id": p.id, "label": f"purchase {p.date}: {ds.parties[p.party_id].name} Rs {p.total:,.0f}", "cites": _cites(p.provenance)})
    for idx, m in enumerate(ds.payments):
        ops.append({"op": "record_payment", "id": m.id, "label": f"payment {'received from' if m.direction == 'in' else 'paid to'} {ds.parties[m.party_id].name} Rs {m.amount:,.0f}", "cites": _cites(m.provenance)})
    counts: dict[str, int] = {}
    for o in ops:
        counts[o["op"]] = counts.get(o["op"], 0) + 1
    amounts = {"opening_udhaar": round(sum(o.amount for o in ds.openings), 2),
               "sales": round(sum(s.total for s in ds.sales), 2),
               "payments_in": round(sum(p.amount for p in ds.payments if p.direction == "in"), 2)}
    plan = {"erps": keys, "ops": ops, "counts": counts, "amounts": amounts, "cutover": cutover or {},
            "health_before": score_raw(ds), "health_after": score_clean(ds),
            "xray_count": len(ds.xray), "warnings": ds.warnings[:50]}
    plan["hash"] = plan_hash(plan)
    return plan


def plan_preview(plan: dict, per_op: int = PREVIEW_PER_OP) -> dict:
    """What the approval screen shows: counts, amounts and the first rows of each kind (not 30,000 rows).
    The hash still covers every op, so the owner approves the full plan."""
    seen: dict[str, int] = {}
    preview = []
    for o in plan.get("ops", []):
        if seen.get(o["op"], 0) < per_op:
            preview.append(o)
        seen[o["op"]] = seen.get(o["op"], 0) + 1
    return {k: v for k, v in plan.items() if k != "ops"} | {"ops": preview, "ops_total": len(plan.get("ops", [])),
                                                           "ops_truncated": len(plan.get("ops", [])) > len(preview)}


def plan_hash(plan: dict) -> str:
    core = json.dumps({"erps": plan["erps"], "ops": [(o["op"], o["id"]) for o in plan["ops"]]}, sort_keys=True)
    return hashlib.sha256(core.encode()).hexdigest()[:16]


def _cites(prov) -> list[str]:
    return [p.cite() for p in (prov or [])[:3]]


def execute(ds: Dataset, adapter: ERPAdapter | Callable[[], ERPAdapter], *, on_progress: Callable[[dict], None] | None = None,
            existing_links: dict[str, dict] | None = None, live: bool = False, threads: int = 1,
            deadline: float | None = None, checkpoint: Callable[[dict], None] | None = None,
            checkpoint_every: int = 50) -> dict:
    """Run the plan on one ERP. Resumable: anything already in `links` is skipped, so a chunk that stopped
    at the deadline continues where it left off. `adapter` may be a factory: with threads > 1 each thread
    gets its own client (XML-RPC / HTTP sessions are not shared between threads).
    Returns {links, results, errors, summary, done}."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    factory = adapter if callable(adapter) and not isinstance(adapter, ERPAdapter) else (lambda a=adapter: a)
    first = factory()
    local = threading.local()
    lock = threading.Lock()
    links: dict[str, dict] = dict(existing_links or {})
    results: list[dict] = []
    errors: list[dict] = []
    stopped = {"v": False}
    written = {"n": 0}

    def client() -> ERPAdapter:
        if threads <= 1:
            return first
        if not hasattr(local, "a"):
            local.a = factory()
        return local.a

    def ref(cid: str) -> ErpRef:
        return ErpRef(**links[cid])

    def step(op: str, cid: str, label: str, fn: Callable[[ERPAdapter], ErpRef | None], prov) -> None:
        if cid in links:
            return
        if deadline and time.time() > deadline:
            stopped["v"] = True
            return
        if not first.supports(op) and op not in ("upsert_party", "upsert_item", "create_sale", "record_payment"):
            row = {"op": op, "id": cid, "label": label, "status": "skipped", "reason": f"{first.key} tier does not support {op}"}
            with lock:
                results.append(row)
            return
        t0 = time.time()
        try:
            r = fn(client())
            row = {"op": op, "id": cid, "label": label, "status": "ok", "erp_url": r.url if r else "",
                   "erp_label": r.label if r else "", "cites": _cites(prov), "ms": int((time.time() - t0) * 1000)}
            snap = None
            with lock:
                links[cid] = r.__dict__ if r else {"erp": first.key, "model": op, "id": "done", "url": "", "label": label}
                written["n"] += 1
                if checkpoint and written["n"] % checkpoint_every == 0:
                    snap = dict(links)
            if snap is not None:  # a crash mid-chunk must not write the same record twice on retry
                checkpoint(snap)
        except Exception as e:  # keep going; report precisely
            log.exception("step failed")
            row = {"op": op, "id": cid, "label": label, "status": "error", "error": str(e)[:400], "cites": _cites(prov)}
            with lock:
                errors.append(row)
        with lock:
            results.append(row)
        if on_progress:
            try:
                on_progress(row)
            except Exception:
                log.warning("progress callback failed")

    def phase(tasks: list[tuple]) -> None:
        tasks = [t for t in tasks if t[1] not in links]
        if not tasks or stopped["v"]:
            return
        if threads <= 1:
            for t in tasks:
                step(*t)
        else:
            with ThreadPoolExecutor(max_workers=threads) as ex:
                list(ex.map(lambda t: step(*t), tasks))

    phase([("upsert_party", p.id, p.name, lambda a, p=p: a.upsert_party(p), p.provenance) for p in ds.parties.values()])
    phase([("upsert_item", i.id, i.name, lambda a, i=i: a.upsert_item(i), i.provenance) for i in ds.items.values()])
    phase([("set_stock", f"stock:{s.item_id}", f"{ds.items[s.item_id].name} = {s.qty:g}",
            lambda a, s=s: a.set_stock(s, ref(s.item_id)), s.provenance)
           for s in {s.item_id: s for s in ds.stock}.values() if s.item_id in links])
    phase([("set_opening", f"opening:{o.party_id}", f"{ds.parties[o.party_id].name} {o.amount:g}",
            lambda a, o=o: a.set_opening(o, ref(o.party_id)), o.provenance) for o in ds.openings if o.party_id in links])
    phase([("create_sale", s.id, f"{ds.parties[s.party_id].name} {s.total:g}",
            lambda a, s=s: a.create_sale(s, ref(s.party_id), {l.item_id: ref(l.item_id) for l in s.lines}, live=live), s.provenance)
           for s in sorted(ds.sales, key=lambda x: x.date) if s.party_id in links and all(l.item_id in links for l in s.lines)])
    phase([("create_purchase", p.id, f"{ds.parties[p.party_id].name} {p.total:g}",
            lambda a, p=p: a.create_purchase(p, ref(p.party_id), {l.item_id: ref(l.item_id) for l in p.lines}), p.provenance)
           for p in sorted(ds.purchases, key=lambda x: x.date) if p.party_id in links and all(l.item_id in links for l in p.lines)])
    phase([("record_payment", m.id, f"{ds.parties[m.party_id].name} {m.amount:g}",
            lambda a, m=m: a.record_payment(m, ref(m.party_id)), m.provenance) for m in ds.payments if m.party_id in links])
    ok = sum(1 for r in results if r["status"] == "ok")
    return {"erp": first.key, "links": links, "results": results, "errors": errors, "done": not stopped["v"],
            "summary": {"ok": ok, "errors": len(errors), "skipped": sum(1 for r in results if r["status"] == "skipped")}}


def xray_report(ds: Dataset) -> dict[str, Any]:
    groups: dict[str, list[dict]] = {}
    for x in ds.xray:
        groups.setdefault(x.kind, []).append({"before": x.before, "after": x.after, "reason": x.reason, "cites": _cites(x.provenance)})
    return {"health_before": score_raw(ds), "health_after": score_clean(ds), "groups": groups, "total": len(ds.xray)}
