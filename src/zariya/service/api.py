"""HTTP API Lambda (API Gateway HTTP API, payload v2; also served by scripts/dev_server.py locally).
Every request needs the x-zariya-key header; the key maps to exactly one tenant. Risky actions
(ERP writes) only happen through explicit approve endpoints, and each approval is audited."""
from __future__ import annotations

import base64
import hmac
import json
import os
import re
import time
from pathlib import Path

from .. import config
from ..adapters import registry
from ..store import default_store, new_id
from .common import adapter, jlog, load_links, load_master, merge_master, save_links, save_master, sm

_PKG_SAMPLES = Path(__file__).resolve().parents[1] / "samples"  # copied in at build time
SAMPLES = _PKG_SAMPLES if _PKG_SAMPLES.exists() else Path(__file__).resolve().parents[3] / "sample_data" / "al_noor_traders"
_keys: dict | None = None
_store = None


def store():
    global _store
    _store = _store or default_store()
    return _store


def tenant_for(key: str) -> str | None:
    global _keys
    if _keys is None:
        local = os.environ.get("ZARIYA_LOCAL_KEYS")  # dev only: "key=tenant"
        if local:
            k, t = local.split("=", 1)
            _keys = {k: t}
        else:
            _keys = json.loads(sm().get_secret_value(SecretId=config.DEMO_KEYS_SECRET)["SecretString"])["keys"]
    for k, t in _keys.items():
        if key and hmac.compare_digest(key, k):
            return t
    return None


def resp(status: int, body) -> dict:
    return {"statusCode": status, "headers": {"content-type": "application/json", "cache-control": "no-store"},
            "body": json.dumps(body, default=str)}


def _sfn():
    import boto3
    return boto3.client("stepfunctions", region_name=config.REGION)


def _lambda():
    import boto3
    return boto3.client("lambda", region_name=config.REGION)


def _safe_name(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name.rsplit("/", 1)[-1])[:80]
    if not re.search(r"\.(xlsx|xlsm|csv|txt|png|jpe?g|webp)$", name, re.I):
        raise ValueError("unsupported file type (xlsx, csv, txt chat export, png/jpg photo)")
    return name


def handler(event, context=None):
    t0 = time.time()
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/")
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    try:
        body = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return resp(400, {"error": "invalid json"})
    if path == "/api/health":
        return resp(200, {"ok": True, "service": "zariya-ai"})
    tenant = tenant_for(headers.get("x-zariya-key", ""))
    if not tenant:
        return resp(401, {"error": "missing or invalid access key"})
    actor = f"{tenant}:owner"
    try:
        out = route(method, path, body, tenant, actor)
        jlog("api", method=method, path=re.sub(r"/[A-Z]\d{14}-[0-9a-f]{8}", "/{id}", path), status=out["statusCode"], ms=int((time.time() - t0) * 1000))
        return out
    except (ValueError, KeyError) as e:
        return resp(400, {"error": str(e)[:300]})
    except PermissionError as e:
        return resp(403, {"error": str(e)[:300]})
    except Exception as e:  # never leak internals/secrets
        jlog("api.error", path=path, error=type(e).__name__)
        return resp(500, {"error": f"internal error ({type(e).__name__})"})


def route(method: str, path: str, body: dict, tenant: str, actor: str) -> dict:
    st = store()
    m = re.match

    if method == "GET" and path == "/api/erps":
        status = registry.credential_status(sm(), config.SECRET_PREFIX, tenant)
        return resp(200, {"erps": [s.__dict__ | {"connection": status.get(s.erp, "missing")} for s in registry.skills()]})

    if method == "POST" and path == "/api/uploads":
        import boto3
        name = _safe_name(body["filename"])
        key = f"tenants/{tenant}/uploads/{new_id('U')}/{name}"
        if st.local:  # local dev server accepts the PUT itself
            return resp(200, {"key": key, "url": f"/local-upload/{key}", "headers": {}})
        from botocore.config import Config
        s3 = boto3.client("s3", region_name=config.REGION, config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
        # bucket default encryption (SSE-KMS, bucket key) applies to the object
        url = s3.generate_presigned_url("put_object", Params={"Bucket": config.BUCKET, "Key": key}, ExpiresIn=600)
        return resp(200, {"key": key, "url": url, "headers": {}})

    if method == "POST" and path == "/api/demo/sample-files":  # copy bundled fictional sample data into the tenant
        keys = []
        for f in sorted(SAMPLES.glob("*")):
            if body.get("only") and f.name not in body["only"]:
                continue
            keys.append(st.put_blob(tenant, f"uploads/{new_id('U')}/{f.name}", f.read_bytes()))
        return resp(200, {"keys": keys})

    if method == "POST" and path == "/api/jobs":
        files = [k for k in body.get("files", []) if k.startswith(f"tenants/{tenant}/")]
        if not files:
            raise ValueError("no files")
        erps = [e for e in body.get("erps", config.DEFAULT_ERPS) if e in registry.ADAPTERS]
        job = {"id": new_id("J"), "status": "parsing", "files": files, "erps": erps, "use_llm": body.get("use_llm", True),
               "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        st.put(tenant, f"JOB#{job['id']}", job)
        if config.STATE_MACHINE_ARN:
            _sfn().start_execution(stateMachineArn=config.STATE_MACHINE_ARN, name=job["id"], input=json.dumps({"tenant": tenant, "job_id": job["id"], "erps": erps}))
        else:  # local dev: run the parse step inline
            from .worker import handler as worker
            worker({"action": "parse", "tenant": tenant, "job_id": job["id"]})
        return resp(202, {"job_id": job["id"]})

    if method == "GET" and path == "/api/jobs":
        return resp(200, {"jobs": [_public(j) for j in st.query(tenant, "JOB#", limit=20)]})

    if (g := m(r"^/api/jobs/([A-Za-z0-9-]+)$", path)) and method == "GET":
        job = st.get(tenant, f"JOB#{g[1]}")
        if not job:
            return resp(404, {"error": "not found"})
        out = _public(job)
        if job["status"] not in ("parsing",):
            out["plan"] = st.get_blob(tenant, f"jobs/{job['id']}/plan.json")
            out["xray"] = st.get_blob(tenant, f"jobs/{job['id']}/xray.json")
        if job["status"] in ("done", "executing", "failed"):
            out["erp_results"] = {e: st.get_blob(tenant, f"jobs/{job['id']}/result_{e}.json") for e in job["erps"]}
        return resp(200, out)

    if (g := m(r"^/api/jobs/([A-Za-z0-9-]+)/(approve|reject)$", path)) and method == "POST":
        job = st.get(tenant, f"JOB#{g[1]}")
        if not job or job["status"] not in ("awaiting_approval", "planned"):
            raise ValueError("job is not waiting for approval")
        if g[2] == "reject":
            st.audit(tenant, actor, "migration.reject", {"job": job["id"], "plan_hash": job["plan_hash"]})
            if job.get("task_token"):
                _sfn().send_task_failure(taskToken=job["task_token"], error="Rejected", cause="owner rejected the plan")
            job.update(status="rejected")
            job.pop("task_token", None)
            st.put(tenant, f"JOB#{job['id']}", job)
            return resp(200, _public(job))
        if body.get("plan_hash") != job["plan_hash"]:
            raise PermissionError("plan changed since you reviewed it: reload and approve again")
        if config.STATE_MACHINE_ARN and not job.get("task_token"):
            raise ValueError("plan is still being prepared: try again in a few seconds")
        job.update(status="executing", approved_hash=job["plan_hash"], approved_by=actor, approved_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        st.put(tenant, f"JOB#{job['id']}", job)
        st.audit(tenant, actor, "migration.approve", {"job": job["id"], "plan_hash": job["plan_hash"], "erps": job["erps"], "counts": job.get("plan_counts")})
        if job.get("task_token"):
            _sfn().send_task_success(taskToken=job["task_token"], output=json.dumps({"approved": True}))
        else:  # local dev
            from .worker import handler as worker
            res = [worker({"action": "execute", "tenant": tenant, "job_id": job["id"], "erp": e}) for e in job["erps"]]
            worker({"action": "finalize", "tenant": tenant, "job_id": job["id"], "results": res})
        return resp(200, _public(st.get(tenant, f"JOB#{job['id']}")))

    if method == "POST" and path == "/api/sync/messages":
        from ..sync import propose
        if body.get("photo_key"):
            key = body["photo_key"]
            if not key.startswith(f"tenants/{tenant}/"):
                raise PermissionError("cross-tenant key")
            ev = {"action": "sync_photo", "tenant": tenant, "key": key, "sender": body.get("sender", "owner")}
            if config.WORKER_FUNCTION:
                _lambda().invoke(FunctionName=config.WORKER_FUNCTION, InvocationType="Event", Payload=json.dumps(ev).encode())
                return resp(202, {"queued": True})
            from .worker import handler as worker
            return resp(200, worker(ev))
        text = str(body.get("text", ""))[:2000]
        if not text.strip():
            raise ValueError("empty message")
        ps = propose(st, tenant, load_master(st, tenant), text=text, sender=str(body.get("sender", "owner"))[:60])
        return resp(200, {"proposals": ps})

    if method == "GET" and path == "/api/sync/proposals":
        return resp(200, {"proposals": st.query(tenant, "PROPOSAL#", limit=50)})

    if (g := m(r"^/api/sync/proposals/([A-Za-z0-9-]+)/decide$", path)) and method == "POST":
        from ..sync import decide
        decision = body.get("decision")
        if decision not in ("approve", "reject"):
            raise ValueError("decision must be approve or reject")
        erp = body.get("erp") or config.DEFAULT_ERPS[0]
        if erp not in registry.ADAPTERS:
            raise ValueError("unknown erp")
        if decision == "reject":
            return resp(200, decide(st, tenant, g[1], "reject", actor))
        links = load_links(st, tenant, erp)
        p = decide(st, tenant, g[1], "approve", actor, adapter=adapter(tenant, erp), links=links, edits=body.get("edits"))
        save_links(st, tenant, erp, links)
        _remember(st, tenant, p)
        return resp(200, p)

    if method == "GET" and path == "/api/trust":
        from ..sync import trust
        return resp(200, trust(st, tenant))

    if method == "POST" and path == "/api/ask":
        from ..ask import ask
        erp = body.get("erp") or config.DEFAULT_ERPS[0]
        if erp not in registry.ADAPTERS:
            raise ValueError("unknown erp")
        q = str(body.get("question", ""))[:500]
        if not q.strip():
            raise ValueError("empty question")
        out = ask(q, adapter(tenant, erp))
        st.audit(tenant, actor, "ask.read", {"erp": erp, "tool": out.get("tool")})
        return resp(200, out)

    if method == "GET" and path == "/api/audit":
        return resp(200, {"audit": st.query(tenant, "AUDIT#", limit=100)})

    return resp(404, {"error": f"no route {method} {path}"})


def _public(job: dict) -> dict:
    return {k: v for k, v in job.items() if k != "task_token"}


def _remember(st, tenant: str, p: dict) -> None:
    """After an approved sync, add any new party/item to the master list for future resolution."""
    from ..canonical import Dataset, Item, Party
    if not p.get("party") and not p.get("items"):
        return
    master = load_master(st, tenant)
    new = Dataset()
    if p.get("party"):
        pd = p["party"]
        party = Party(pd["name"], roles=pd["roles"], phone=pd.get("phone"), city=pd.get("city"), aliases=pd.get("aliases", []))
        party.id = pd["id"]
        new.parties[party.id] = party
    for iid, it in (p.get("items") or {}).items():
        item = Item(it["name"], uom=it["uom"], sale_price=it.get("sale_price"), cost_price=it.get("cost_price"), aliases=it.get("aliases", []))
        item.id = iid
        new.items[iid] = item
    save_master(st, tenant, merge_master(master, new))
