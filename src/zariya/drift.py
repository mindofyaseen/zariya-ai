"""ERP drift detector: does the ERP still say what the proofs say?

Zariya knows exactly what it wrote to each ERP (the approved migration + approved daily entries, each with
its source proof). Someone can later change the ERP directly (edit an invoice, delete a payment, add a
customer). This compares, per customer, the udhaar the ERP shows now with the udhaar the proofs support,
and also compares two ERPs of the same business with each other.

Conflict handling: a drift item is never "fixed" silently. The owner decides:
  accept_erp      the ERP is right (e.g. a discount agreed on the phone): recorded with the ERP value; the
                  item stays quiet while the ERP keeps that value, and comes back if it changes again
  retry_writes    Zariya's own writes failed for this business: re-run only the failed writes (idempotent)
  investigate     keep it open with a note
  ignore          hide it
The first decision wins; a second, different decision on the same item is refused as a conflict."""
from __future__ import annotations

import hashlib
import time

from .books import expected_receivables, written_books
from .store import Store

TOLERANCE = 1.0  # Rs


def _rs(n: float) -> str:
    return f"Rs {n:,.0f}"


def _id(erp: str, party: str) -> str:
    return "D-" + hashlib.sha1(f"{erp}|{party.lower()}".encode()).hexdigest()[:10]


def detect(st: Store, tenant: str, erp: str, adapter) -> dict:
    written, job = written_books(st, tenant, erp)
    expected = expected_receivables(written)
    actual = {r["party"]: r for r in adapter.receivables()}
    failed: dict[str, int] = {}
    if job:
        res = st.get_blob(tenant, f"jobs/{job}/result_{erp}.json") or {}
        for e in res.get("errors", []):
            failed[e.get("label", "").rsplit(" ", 1)[0]] = failed.get(e.get("label", "").rsplit(" ", 1)[0], 0) + 1
    decisions = {d["id"]: d for d in st.query(tenant, f"DRIFTDEC#{erp}#", limit=2000)}
    items = []
    for name in sorted(set(expected) | set(actual)):
        exp = expected.get(name, {}).get("amount", 0.0)
        act = actual.get(name, {}).get("amount", 0.0)
        diff = round(act - exp, 2)
        if abs(diff) <= TOLERANCE:
            continue
        if name not in expected:
            kind, text = "only_in_erp", f"{name}: ERP mein {_rs(act)} udhaar hai, lekin Zariya ke kisi proof mein yeh customer nahi"
        elif name not in actual and exp > TOLERANCE:
            kind, text = "missing_in_erp", f"{name}: proofs ke mutabiq {_rs(exp)} udhaar hona chahiye, ERP mein kuch nahi"
        elif diff < 0:
            kind, text = "erp_lower", f"{name}: ERP {_rs(act)} dikha raha hai, proofs {_rs(exp)} kehte hain ({_rs(-diff)} kam)"
        else:
            kind, text = "erp_higher", f"{name}: ERP {_rs(act)} dikha raha hai, proofs {_rs(exp)} kehte hain ({_rs(diff)} zyada)"
        did = _id(erp, name)
        dec = decisions.get(did)
        if dec and dec["decision"] == "accept_erp" and abs(dec.get("erp_value", 0) - act) <= TOLERANCE:
            continue  # owner already accepted this exact ERP value
        if dec and dec["decision"] == "ignore":
            continue
        items.append({"id": did, "erp": erp, "party": name, "kind": kind, "expected": round(exp, 2), "erp_value": round(act, 2),
                      "difference": diff, "text": text, "erp_url": actual.get(name, {}).get("ref_url", ""),
                      "proof_docs": expected.get(name, {}).get("docs", 0), "failed_writes": failed.get(name, 0),
                      "decision": dec})
    items.sort(key=lambda x: -abs(x["difference"]))
    out = {"erp": erp, "job": job, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "customers_checked": len(set(expected) | set(actual)), "drift_count": len(items),
           "drift_amount": round(sum(abs(i["difference"]) for i in items), 2),
           "by_kind": {k: sum(1 for i in items if i["kind"] == k) for k in ("erp_lower", "erp_higher", "missing_in_erp", "only_in_erp")},
           "items": items[:300]}
    st.put_blob(tenant, f"drift/{erp}.json", out)
    return out


def compare_erps(results: dict[str, list[dict]]) -> list[dict]:
    """Two ERPs of the same business should agree. results: erp -> receivables rows."""
    keys = list(results)
    if len(keys) < 2:
        return []
    a, b = keys[0], keys[1]
    ra = {r["party"]: r["amount"] for r in results[a]}
    rb = {r["party"]: r["amount"] for r in results[b]}
    out = []
    for name in sorted(set(ra) | set(rb)):
        d = round(ra.get(name, 0) - rb.get(name, 0), 2)
        if abs(d) > TOLERANCE:
            out.append({"party": name, a: ra.get(name, 0), b: rb.get(name, 0), "difference": d,
                        "text": f"{name}: {a} {_rs(ra.get(name, 0))} vs {b} {_rs(rb.get(name, 0))}"})
    return sorted(out, key=lambda x: -abs(x["difference"]))


def decide(st: Store, tenant: str, erp: str, drift_id: str, decision: str, actor: str, note: str = "") -> dict:
    if decision not in ("accept_erp", "retry_writes", "investigate", "ignore"):
        raise ValueError("decision must be accept_erp, retry_writes, investigate or ignore")
    last = st.get_blob(tenant, f"drift/{erp}.json") or {}
    item = next((i for i in last.get("items", []) if i["id"] == drift_id), None)
    if not item:
        raise ValueError("drift item not found (run the check again)")
    rec = {"id": drift_id, "erp": erp, "party": item["party"], "decision": decision, "erp_value": item["erp_value"],
           "expected": item["expected"], "note": note[:300], "by": actor, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "status": "investigating" if decision == "investigate" else "decided"}
    sk = f"DRIFTDEC#{erp}#{drift_id}"
    prev = st.get(tenant, sk)
    if prev and prev["decision"] != decision and prev["decision"] != "investigate":
        raise PermissionError(f"conflict: {prev['by']} already decided '{prev['decision']}' at {prev['at']}; reopen it first")
    if prev and prev["decision"] == "investigate":  # a soft decision: the first final decision replaces it
        if not st.transition(tenant, sk, ("investigating",), rec):
            raise PermissionError("conflict: someone decided this drift item at the same moment")
    elif not st.put_new(tenant, sk, rec):
        raise PermissionError("conflict: someone decided this drift item at the same moment")
    st.audit(tenant, actor, "drift.decide", {k: rec[k] for k in ("id", "erp", "party", "decision", "erp_value", "expected")})
    return rec


def reopen(st: Store, tenant: str, erp: str, drift_id: str, actor: str) -> dict:
    st.delete(tenant, f"DRIFTDEC#{erp}#{drift_id}")
    st.audit(tenant, actor, "drift.reopen", {"id": drift_id, "erp": erp})
    return {"id": drift_id, "reopened": True}
