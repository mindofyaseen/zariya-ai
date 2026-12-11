"""Worker Lambda. Invoked by Step Functions (migration workflow) and asynchronously by the API
(photo sync). Actions: parse, await_approval, execute, finalize, sync_photo."""
from __future__ import annotations

import time

from .. import config
from ..migration import build_plan, execute, xray_report
from ..store import default_store
from .common import adapter, ingest, jlog, load_links, load_master, merge_master, save_links, save_master

store = None


def _store():
    global store
    store = store or default_store()
    return store


def _job(tenant, job_id):
    j = _store().get(tenant, f"JOB#{job_id}")
    if not j:
        raise ValueError("job not found")
    return j


def _save(tenant, job):
    job["updated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    _store().put(tenant, f"JOB#{job['id']}", job)


def handler(event, context=None):
    action, tenant = event["action"], event["tenant"]
    st = _store()
    jlog("worker.start", action=action, tenant=tenant, job=event.get("job_id"))

    if action == "parse":
        job = _job(tenant, event["job_id"])
        ds, reports = ingest(st, tenant, job["files"], use_llm=job.get("use_llm", True))
        st.put_blob(tenant, f"jobs/{job['id']}/dataset.json", ds.to_dict())
        plan = build_plan(ds, job["erps"])
        st.put_blob(tenant, f"jobs/{job['id']}/plan.json", plan)
        xr = xray_report(ds)
        job.update(status="planned", files_report=reports, plan_hash=plan["hash"], plan_counts=plan["counts"],
                   health_before=plan["health_before"], health_after=plan["health_after"], xray_total=xr["total"],
                   warnings=ds.warnings[:50])
        st.put_blob(tenant, f"jobs/{job['id']}/xray.json", xr)
        _save(tenant, job)
        return {"tenant": tenant, "job_id": job["id"], "erps": job["erps"], "plan_hash": plan["hash"]}

    if action == "await_approval":  # called with a Step Functions task token; returns immediately
        job = _job(tenant, event["job_id"])
        job.update(status="awaiting_approval", task_token=event["token"])
        _save(tenant, job)
        return {"ok": True}

    if action == "execute":
        job = _job(tenant, event["job_id"])
        if job.get("approved_hash") != job.get("plan_hash"):
            raise PermissionError("plan not approved (hash mismatch): refusing to write to the ERP")
        from ..canonical import Dataset
        ds = Dataset.from_dict(st.get_blob(tenant, f"jobs/{job['id']}/dataset.json"))
        erp = event["erp"]
        a = adapter(tenant, erp)
        progress = {"n": 0}

        def on_progress(row):
            progress["n"] += 1
            if progress["n"] % 5 == 0:
                j = _job(tenant, job["id"])
                j.setdefault("progress", {})[erp] = progress["n"]
                _save(tenant, j)

        res = execute(ds, a, on_progress=on_progress, existing_links=load_links(st, tenant, erp))
        save_links(st, tenant, erp, res["links"])
        st.put_blob(tenant, f"jobs/{job['id']}/result_{erp}.json", {k: res[k] for k in ("erp", "results", "errors", "summary")})
        st.audit(tenant, "migration-engine", "migration.erp_write", {"job": job["id"], "erp": erp, "plan_hash": job["plan_hash"], **res["summary"]})
        return {"erp": erp, **res["summary"]}

    if action == "finalize":
        job = _job(tenant, event["job_id"])
        from ..canonical import Dataset
        ds = Dataset.from_dict(st.get_blob(tenant, f"jobs/{job['id']}/dataset.json"))
        save_master(st, tenant, merge_master(load_master(st, tenant), ds))
        job.update(status="done", results={r["erp"]: {k: r[k] for k in ("ok", "errors", "skipped")} for r in event.get("results", [])})
        job.pop("task_token", None)
        _save(tenant, job)
        return {"ok": True}

    if action == "fail":
        job = _job(tenant, event["job_id"])
        job.update(status=event.get("status", "failed"), error=str(event.get("error", ""))[:500])
        job.pop("task_token", None)
        _save(tenant, job)
        return {"ok": True}

    if action == "sync_photo":
        from ..parsers.photo import read_photo
        from ..canonical import Dataset
        from ..sync import propose
        raw = st.get_blob(tenant, event["key"], as_json=False)
        name = event["key"].rsplit("/", 1)[-1]
        _, meta = read_photo(name, raw, Dataset())
        ps = propose(st, tenant, load_master(st, tenant), photo_events=meta["events"], transcript=meta["transcript"],
                     photo_name=name, sender=event.get("sender", "owner"), channel="photo")
        return {"proposals": [p["id"] for p in ps]}

    raise ValueError(f"unknown action {action}")
