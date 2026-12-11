"""HTTP API Lambda (API Gateway HTTP API, payload v2; also served by scripts/dev_server.py locally).
Every request needs the x-zariya-key header; the key maps to exactly one tenant. Risky actions
(ERP writes) only happen through explicit approve endpoints, and each approval is audited."""
from __future__ import annotations

import base64
import hashlib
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
_REPO_SAMPLES = Path(__file__).resolve().parents[3] / "sample_data"
SAMPLE_SETS = {"small": "al_noor_traders", "500": "al_noor_full_500", "5000": "al_noor_full_5000"}


def sample_dir(name: str) -> Path:
    folder = SAMPLE_SETS.get(str(name or "small"), "al_noor_traders")
    return (_PKG_SAMPLES / folder) if _PKG_SAMPLES.exists() else (_REPO_SAMPLES / folder)
_keys: dict | None = None
_store = None


def store():
    global _store
    _store = _store or default_store()
    return _store


_session_secret: bytes | None = None


def _load_keys() -> None:
    global _keys, _session_secret
    if _keys is not None:
        return
    local = os.environ.get("ZARIYA_LOCAL_KEYS")  # dev only: "key=tenant"
    if local:
        k, t = local.split("=", 1)
        _keys, _session_secret = {k: t}, hashlib.sha256(("session|" + k).encode()).digest()
        return
    doc = json.loads(sm().get_secret_value(SecretId=config.DEMO_KEYS_SECRET)["SecretString"])
    _keys = doc["keys"]
    _session_secret = (doc.get("session_secret") or "").encode() or None


def _sign(payload: str) -> str:
    return hmac.new(_session_secret, payload.encode(), hashlib.sha256).hexdigest()[:32]


def issue_session(tenant: str, seconds: int) -> dict:
    """Short-lived judge session: "zs1.<tenant>.<expiry>.<hmac>". No database row, nothing to revoke but the secret."""
    _load_keys()
    if not _session_secret:
        raise PermissionError("demo sessions are not enabled")
    exp = int(time.time()) + seconds
    payload = f"zs1.{tenant}.{exp}"
    return {"token": f"{payload}.{_sign(payload)}", "tenant": tenant, "expires": exp}


def tenant_for(key: str) -> str | None:
    """Returns the tenant for a long-lived demo key or a valid, unexpired judge session token."""
    _load_keys()
    if key and key.startswith("zs1.") and _session_secret:
        parts = key.split(".")
        if len(parts) == 4 and parts[2].isdigit() and int(parts[2]) > time.time() and                 hmac.compare_digest(_sign(".".join(parts[:3])), parts[3]):
            return parts[1]
        return None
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
    if not re.search(r"\.(xlsx|xlsm|csv|txt|zip|png|jpe?g|webp)$", name, re.I):
        raise ValueError("unsupported file type (xlsx, csv, txt chat export, zip of chat exports, png/jpg photo)")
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
    if method == "POST" and path == "/api/demo/session":  # "Demo shuru karein": no key, rate limited per IP
        ip = event.get("requestContext", {}).get("http", {}).get("sourceIp", "unknown")
        bucket = hashlib.sha256(ip.encode()).hexdigest()[:16]  # the raw IP is never stored
        try:
            n = store().incr("platform", f"RATE#session#{bucket}#{time.strftime('%Y%m%d%H', time.gmtime())}", 3700)
            hour = time.strftime('%Y%m%d%H', time.gmtime())
            total = store().incr("platform", f"RATE#session#all#{hour}", 3700)  # behind a proxy the IP can be shared
            if n > config.DEMO_SESSIONS_PER_IP_HOUR or total > config.DEMO_SESSIONS_PER_HOUR:
                return resp(429, {"error": "too many demo sessions from this network, try again in an hour"})
            sess = issue_session(config.DEMO_TENANT, config.DEMO_SESSION_SECONDS)
        except PermissionError as e:
            return resp(403, {"error": str(e)})
        store().audit(config.DEMO_TENANT, "judge-session", "demo.session_started", {"expires": sess["expires"]})
        jlog("api", method=method, path=path, status=200, ms=int((time.time() - t0) * 1000))
        return resp(200, sess)
    key = headers.get("x-zariya-key", "")
    tenant = tenant_for(key)
    if not tenant:
        return resp(401, {"error": "session expired or invalid access key" if key.startswith("zs1.") else "missing or invalid access key"})
    actor = f"{tenant}:{'judge-session' if key.startswith('zs1.') else 'owner'}"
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
        for f in sorted(sample_dir(body.get("set")).glob("*")):
            if f.suffix.lower() in (".md", ".json") or (body.get("only") and f.name not in body["only"]):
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
            from ..migration import plan_preview
            plan = st.get_blob(tenant, f"jobs/{job['id']}/plan.json")
            out["plan"] = plan_preview(plan) if plan else None
            out["xray"] = _trim_xray(st.get_blob(tenant, f"jobs/{job['id']}/xray.json"))
        if job["status"] in ("done", "executing", "failed"):
            out["erp_results"] = {e: _trim_result(st.get_blob(tenant, f"jobs/{job['id']}/result_{e}.json")) for e in job["erps"]}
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
            res = []
            for e in job["erps"]:  # same chunk loop as the Step Functions Choice state
                r = {"chunk": 0, "done_ops": 0, "done": False}
                while not r["done"] and r["chunk"] < 40:
                    r = worker({"action": "execute", "tenant": tenant, "job_id": job["id"], "erp": e,
                                "chunk": r["chunk"], "done_ops": r["done_ops"]})
                res.append(r)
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

    # ---------- insights: Leakage Finder, Galti Pakar, credit score ----------
    if method == "GET" and path == "/api/insights":
        ins = _insights(st, tenant)
        if not ins:
            return resp(200, {"empty": True})
        fs = ins["findings"]
        trim = lambda c: c | {"promise_log": c.get("promise_log", [])[-5:]}  # noqa: E731
        decided = {d["finding"]: d for d in st.query(tenant, "FINDING#", limit=1000)}
        return resp(200, {"as_of": ins["as_of"], "job": ins.get("job"), "summary": ins["summary"],
                          "findings": {k: [f | {"decision_by_owner": decided.get(f["id"])} for f in fs if f["kind"] == k][:150]
                                       for k in ("leakage", "mismatch", "payment_not_in_books")},
                          "credit": [trim(c) for c in ins["credit"][:300]]})

    if (g := m(r"^/api/findings/(F-[0-9a-f]{10})/decide$", path)) and method == "POST":
        ins = _insights(st, tenant) or {}
        f = next((x for x in ins.get("findings", []) if x["id"] == g[1]), None)
        if not f:
            raise ValueError("finding not found")
        decision = body.get("decision")
        if decision not in ("bill", "receipt", "keep_books", "use_other", "ignore"):
            raise ValueError("decision must be bill, receipt, keep_books, use_other or ignore")
        out = {"finding": f["id"], "kind": f["kind"], "decision": decision, "by": actor,
               "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        if decision in ("bill", "receipt"):  # becomes a normal pending entry: the ERP write still needs approval
            from ..canonical import Dataset
            from ..sync import proposal_from_doc
            held = Dataset.from_dict(st.get_blob(tenant, "insights/held.json") or {})
            doc = next((d for d in held.sales + held.payments if d.id == f["doc_id"]), None)
            if not doc:
                raise ValueError("source document not available for this finding")
            kind = "sale" if decision == "bill" else "payment"
            p = proposal_from_doc(st, tenant, held, kind, doc, raw=f["proofs"][0]["raw"] if f["proofs"] else "",
                                  channel="leakage-finder", sender="Zariya", reason="Leakage Finder")
            out["proposal"] = p["id"]
        st.put(tenant, f"FINDING#{f['id']}", out)
        st.audit(tenant, actor, "finding.decide", out)
        return resp(200, out)

    # ---------- Udhaar Recovery Agent ----------
    if method == "POST" and path == "/api/recovery/drafts":
        from .. import recovery
        ins = _insights(st, tenant)
        if not ins:
            raise ValueError("run a migration first (credit scores come from it)")
        return resp(200, {"drafts": recovery.generate_drafts(st, tenant, ins, _business())})

    if method == "GET" and path == "/api/recovery":
        return resp(200, {"items": st.query(tenant, "RECOVERY#", limit=200), "outbox": st.query(tenant, "OUTBOX#", limit=50)})

    if (g := m(r"^/api/recovery/([A-Za-z0-9-]+)/decide$", path)) and method == "POST":
        from .. import recovery
        return resp(200, recovery.decide(st, tenant, g[1], str(body.get("decision")), actor, text=body.get("text")))

    if (g := m(r"^/api/recovery/([A-Za-z0-9-]+)/reply$", path)) and method == "POST":
        from .. import recovery
        text = str(body.get("text", ""))[:500]
        if not text.strip():
            raise ValueError("empty reply")
        return resp(200, recovery.record_reply(st, tenant, g[1], text, actor))

    # ---------- Subah ki report ----------
    if method == "GET" and path == "/api/report/morning":
        from .. import briefing
        return resp(200, briefing.build(st, tenant, _insights(st, tenant), _business()))

    if method == "POST" and path == "/api/report/morning/send":
        from .. import briefing
        rep = briefing.build(st, tenant, _insights(st, tenant), _business())
        return resp(200, {"report": rep, "message": briefing.send(st, tenant, rep, actor)})

    if method == "GET" and path == "/api/audit":
        return resp(200, {"audit": st.query(tenant, "AUDIT#", limit=100)})

    return resp(404, {"error": f"no route {method} {path}"})


_ins_cache: dict[str, tuple[float, dict]] = {}


def _insights(st, tenant: str) -> dict | None:
    """Latest migration insights (S3 blob, a few MB at 5000 clients); cached 30 s per warm Lambda."""
    hit = _ins_cache.get(tenant)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    try:
        ins = st.get_blob(tenant, "insights/latest.json")
    except Exception:
        ins = None
    if ins:
        _ins_cache[tenant] = (time.time(), ins)
    return ins


def _trim_xray(x: dict | None, per_group: int = 40) -> dict | None:
    """The screen shows counts per kind of fix and the first rows; the full report stays in S3."""
    if not x:
        return x
    groups = x.get("groups", {})
    return x | {"groups": {k: v[:per_group] for k, v in groups.items()}, "group_counts": {k: len(v) for k, v in groups.items()}}


def _trim_result(r: dict | None) -> dict | None:
    if not r:
        return r
    linked = [x for x in r.get("results", []) if x.get("erp_url")]
    return r | {"results": linked[:60], "errors": r.get("errors", [])[:50]}


def _business() -> str:
    return (config.OWN_BUSINESS_NAMES or ["Al-Noor Traders"])[0]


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
