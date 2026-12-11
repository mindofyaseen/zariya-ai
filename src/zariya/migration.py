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


def build_plan(ds: Dataset, erps: list[ERPAdapter | str]) -> dict:
    keys = [e if isinstance(e, str) else e.key for e in erps]
    ops: list[dict] = []
    for p in ds.parties.values():
        ops.append({"op": "upsert_party", "id": p.id, "label": f"{'/'.join(p.roles)}: {p.name}", "cites": _cites(p.provenance)})
    for i in ds.items.values():
        ops.append({"op": "upsert_item", "id": i.id, "label": f"item: {i.name} ({i.uom}, Rs {i.sale_price or 0:g})", "cites": _cites(i.provenance)})
    for idx, s in enumerate(ds.stock):
        ops.append({"op": "set_stock", "id": f"stock:{idx}", "label": f"stock: {ds.items[s.item_id].name} = {s.qty:g} {s.uom}", "cites": _cites(s.provenance)})
    for idx, o in enumerate(ds.openings):
        ops.append({"op": "set_opening", "id": f"opening:{idx}", "label": f"opening udhaar: {ds.parties[o.party_id].name} Rs {o.amount:,.0f}", "cites": _cites(o.provenance)})
    for s in sorted(ds.sales, key=lambda x: x.date):
        ops.append({"op": "create_sale", "id": s.id, "label": f"sale {s.date}: {ds.parties[s.party_id].name} Rs {s.total:,.0f} (paid {s.paid:,.0f})", "cites": _cites(s.provenance)})
    for p in sorted(ds.purchases, key=lambda x: x.date):
        ops.append({"op": "create_purchase", "id": p.id, "label": f"purchase {p.date}: {ds.parties[p.party_id].name} Rs {p.total:,.0f}", "cites": _cites(p.provenance)})
    for idx, m in enumerate(ds.payments):
        ops.append({"op": "record_payment", "id": m.id, "label": f"payment {'received from' if m.direction == 'in' else 'paid to'} {ds.parties[m.party_id].name} Rs {m.amount:,.0f}", "cites": _cites(m.provenance)})
    counts: dict[str, int] = {}
    for o in ops:
        counts[o["op"]] = counts.get(o["op"], 0) + 1
    plan = {"erps": keys, "ops": ops, "counts": counts, "health_before": score_raw(ds), "health_after": score_clean(ds),
            "xray_count": len(ds.xray), "warnings": ds.warnings}
    plan["hash"] = plan_hash(plan)
    return plan


def plan_hash(plan: dict) -> str:
    core = json.dumps({"erps": plan["erps"], "ops": [(o["op"], o["id"]) for o in plan["ops"]]}, sort_keys=True)
    return hashlib.sha256(core.encode()).hexdigest()[:16]


def _cites(prov) -> list[str]:
    return [p.cite() for p in (prov or [])[:3]]


def execute(ds: Dataset, adapter: ERPAdapter, *, on_progress: Callable[[dict], None] | None = None,
            existing_links: dict[str, dict] | None = None, live: bool = False) -> dict:
    """Run the plan on one ERP. Returns {links: canonical_id -> ErpRef dict, results: [...], errors: [...]}."""
    links: dict[str, dict] = dict(existing_links or {})
    results: list[dict] = []
    errors: list[dict] = []

    def ref(cid: str) -> ErpRef:
        d = links[cid]
        return ErpRef(**d)

    def step(op: str, cid: str, label: str, fn: Callable[[], ErpRef | None], prov) -> None:
        if not adapter.supports(op) and op not in ("upsert_party", "upsert_item", "create_sale", "record_payment"):
            results.append({"op": op, "id": cid, "label": label, "status": "skipped", "reason": f"{adapter.key} tier does not support {op}"})
            return
        t0 = time.time()
        try:
            r = fn()
            if r:
                links[cid] = r.__dict__
            row = {"op": op, "id": cid, "label": label, "status": "ok", "erp_url": r.url if r else "",
                   "erp_label": r.label if r else "", "cites": _cites(prov), "ms": int((time.time() - t0) * 1000)}
        except Exception as e:  # keep going; report precisely
            log.exception("step failed")
            row = {"op": op, "id": cid, "label": label, "status": "error", "error": str(e)[:400], "cites": _cites(prov)}
            errors.append(row)
        results.append(row)
        if on_progress:
            on_progress(row)

    for p in ds.parties.values():
        if p.id not in links:
            step("upsert_party", p.id, p.name, lambda p=p: adapter.upsert_party(p), p.provenance)
    for i in ds.items.values():
        if i.id not in links:
            step("upsert_item", i.id, i.name, lambda i=i: adapter.upsert_item(i), i.provenance)
    for idx, s in enumerate(ds.stock):
        if s.item_id in links:
            step("set_stock", f"stock:{s.item_id}", f"{ds.items[s.item_id].name} = {s.qty:g}", lambda s=s: adapter.set_stock(s, ref(s.item_id)), s.provenance)
    for o in ds.openings:
        if o.party_id in links:
            step("set_opening", f"opening:{o.party_id}", f"{ds.parties[o.party_id].name} {o.amount:g}", lambda o=o: adapter.set_opening(o, ref(o.party_id)), o.provenance)
    for s in sorted(ds.sales, key=lambda x: x.date):
        if s.party_id in links and all(l.item_id in links for l in s.lines):
            step("create_sale", s.id, f"{ds.parties[s.party_id].name} {s.total:g}",
                 lambda s=s: adapter.create_sale(s, ref(s.party_id), {l.item_id: ref(l.item_id) for l in s.lines}, live=live), s.provenance)
    for p in sorted(ds.purchases, key=lambda x: x.date):
        if p.party_id in links and all(l.item_id in links for l in p.lines):
            step("create_purchase", p.id, f"{ds.parties[p.party_id].name} {p.total:g}",
                 lambda p=p: adapter.create_purchase(p, ref(p.party_id), {l.item_id: ref(l.item_id) for l in p.lines}), p.provenance)
    for m in ds.payments:
        if m.party_id in links:
            step("record_payment", m.id, f"{ds.parties[m.party_id].name} {m.amount:g}", lambda m=m: adapter.record_payment(m, ref(m.party_id)), m.provenance)
    ok = sum(1 for r in results if r["status"] == "ok")
    return {"erp": adapter.key, "links": links, "results": results, "errors": errors,
            "summary": {"ok": ok, "errors": len(errors), "skipped": sum(1 for r in results if r["status"] == "skipped")}}


def xray_report(ds: Dataset) -> dict[str, Any]:
    groups: dict[str, list[dict]] = {}
    for x in ds.xray:
        groups.setdefault(x.kind, []).append({"before": x.before, "after": x.after, "reason": x.reason, "cites": _cites(x.provenance)})
    return {"health_before": score_raw(ds), "health_after": score_clean(ds), "groups": groups, "total": len(ds.xray)}
