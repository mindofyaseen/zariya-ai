"""HTTP API Lambda (API Gateway HTTP API, payload v2; also served by scripts/dev_server.py locally).

Auth: every request carries `x-zariya-key`, which resolves to (business, role):
  zk_...        a business key from the registry (owner or staff), stored hashed
  demo keys     the long-lived demo key(s) from Secrets Manager (owner of the demo business)
  admin keys    the platform admin key; `x-zariya-tenant: <business>` acts inside one business (audited)
  zs1....       a short-lived signed judge session ("Demo shuru karein"); "platform" = read-only admin view
Every route declares which roles may call it (ROUTES); the same table produces the OpenAPI spec.
Risky actions (ERP writes, outbound messages) only happen through explicit approve endpoints, each audited."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from pathlib import Path

from .. import config, context, platform, policy
from ..adapters import registry
from ..store import default_store, new_id
from .common import adapter, jlog, load_links, load_master, merge_master, save_links, save_master, sm

_PKG_SAMPLES = Path(__file__).resolve().parents[1] / "samples"  # copied in at build time
_REPO_SAMPLES = Path(__file__).resolve().parents[3] / "sample_data"
SAMPLE_SETS = {"small": "al_noor_traders", "500": "al_noor_full_500", "5000": "al_noor_full_5000", "bilal": "bilal_store_network", "madina": "madina_electric"}
DEMO_TENANTS = [t for t in os.environ.get("ZARIYA_DEMO_TENANTS", f"{config.DEMO_TENANT},demo-bilal-store,demo-madina-electric").split(",") if t]


def sample_dir(name: str) -> Path:
    folder = SAMPLE_SETS.get(str(name or "small"), "al_noor_traders")
    return (_PKG_SAMPLES / folder) if _PKG_SAMPLES.exists() else (_REPO_SAMPLES / folder)


_keys: dict | None = None
_admin_keys: dict | None = None
_store = None
_session_secret: bytes | None = None


def store():
    global _store
    _store = _store or default_store()
    return _store


def _load_keys() -> None:
    global _keys, _admin_keys, _session_secret
    if _keys is not None:
        return
    local = os.environ.get("ZARIYA_LOCAL_KEYS")  # dev only: "key=tenant"
    if local:
        k, t = local.split("=", 1)
        _keys, _session_secret = {k: t}, hashlib.sha256(("session|" + k).encode()).digest()
        admin = os.environ.get("ZARIYA_LOCAL_ADMIN_KEY")
        _admin_keys = {admin: "platform_admin"} if admin else {}
        return
    doc = json.loads(sm().get_secret_value(SecretId=config.DEMO_KEYS_SECRET)["SecretString"])
    _keys = doc["keys"]
    _admin_keys = doc.get("admin_keys") or {}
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
    """Back-compat helper: the business for a demo key or a valid judge session."""
    r = resolve(key)
    return r[0] if r else None


def resolve(key: str, act_as: str = "") -> tuple[str, str] | None:
    """(tenant, role) or None."""
    _load_keys()
    if not key:
        return None
    if key.startswith("zs1.") and _session_secret:
        parts = key.split(".")
        if len(parts) == 4 and parts[2].isdigit() and int(parts[2]) > time.time() and \
                hmac.compare_digest(_sign(".".join(parts[:3])), parts[3]):
            if parts[1] == platform.PLATFORM:  # read-only multi-business view for judges
                target = act_as if act_as in DEMO_TENANTS else platform.PLATFORM
                return target, "platform_viewer"
            return parts[1], "judge"
        return None
    if key.startswith("zk_"):
        return platform.resolve_key(store(), key)
    for k, role in (_admin_keys or {}).items():
        if hmac.compare_digest(key, k):
            return (act_as or platform.PLATFORM), role
    for k, t in (_keys or {}).items():
        if hmac.compare_digest(key, k):
            return t, "owner"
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


# ------------------------------------------------------------------ route table (permissions + OpenAPI)
O, J, S, A, V = "owner", "judge", "staff", "platform_admin", "platform_viewer"
BIZ_READ = (O, J, A, V)
BIZ_ACT = (O, J, A)
ROUTES: list[tuple[str, str, tuple, str, str]] = [
    ("GET", "/api/me", (O, J, S, A, V), "Who am I: business profile, role, connected ERPs", "business"),
    ("GET", "/api/settings", BIZ_READ, "Business settings (shadow mode, approval threshold, risk alerts, agent limits)", "business"),
    ("PUT", "/api/settings", (O, A), "Change business profile/settings (audited, before/after)", "business"),
    ("POST", "/api/keys", (O, A), "Issue a staff key for this business (shown once)", "business"),
    ("GET", "/api/erps", BIZ_READ, "ERP skill packs with this business's connection status", "erp"),
    ("GET", "/api/erps/capabilities", (O, J, S, A, V), "Honest capability matrix of every ERP adapter", "erp"),
    ("POST", "/api/erps/{erp}/connect", (O, A), "Store ERP credentials in Secrets Manager (never returned) and test them", "erp"),
    ("POST", "/api/erps/{erp}/test", BIZ_ACT, "Health check of a connected ERP", "erp"),
    ("POST", "/api/uploads", (O, J, S, A), "Presigned upload URL for a file (tenant-scoped key)", "migrate"),
    ("POST", "/api/demo/sample-files", BIZ_ACT, "Copy bundled fictional sample files into this business", "migrate"),
    ("POST", "/api/jobs", BIZ_ACT, "Start a migration job (parse -> plan -> approval -> write)", "migrate"),
    ("GET", "/api/jobs", BIZ_READ, "Recent jobs", "migrate"),
    ("GET", "/api/jobs/{id}", BIZ_READ, "Job status, plan preview, X-ray, ERP results", "migrate"),
    ("POST", "/api/jobs/{id}/approve", BIZ_ACT, "Approve the exact plan (plan_hash) -> ERP writes", "migrate"),
    ("POST", "/api/jobs/{id}/reject", BIZ_ACT, "Reject the plan", "migrate"),
    ("POST", "/api/erp-switch", BIZ_ACT, "ERP badlo: export from one ERP, plan, approve, write to another", "migrate"),
    ("POST", "/api/sync/messages", (O, J, S, A), "Daily sync: a message or photo becomes pending proposals", "sync"),
    ("GET", "/api/sync/proposals", (O, J, S, A, V), "Approval queue", "sync"),
    ("POST", "/api/sync/proposals/{id}/decide", BIZ_ACT, "Approve (writes to ERP) or reject one proposal; conflict-safe", "sync"),
    ("GET", "/api/trust", BIZ_READ, "Shadow-mode trust score", "sync"),
    ("POST", "/api/ask", BIZ_READ, "Single-question answer from the ERP (read-only)", "agent"),
    ("POST", "/api/agent", BIZ_READ, "Zariya Agent: multi-step, any ERP, guardrailed, proposals only", "agent"),
    ("GET", "/api/agent/runs", BIZ_READ, "Recent agent runs with traces", "agent"),
    ("GET", "/api/agent/tools", BIZ_READ, "Tools the agent has for this business (generated from ERP capabilities)", "agent"),
    ("GET", "/api/memory", BIZ_READ, "Business facts the agent remembers", "agent"),
    ("DELETE", "/api/memory/{id}", (O, A), "Forget one fact", "agent"),
    ("GET", "/api/insights", BIZ_READ, "Leakage Finder, Galti Pakar, credit scores", "insights"),
    ("POST", "/api/findings/{id}/decide", BIZ_ACT, "Decide a finding (bill / receipt -> proposal; keep books; ignore)", "insights"),
    ("GET", "/api/money-found", BIZ_READ, "Paisa Mila meter with its parts", "insights"),
    ("GET", "/api/forecast", BIZ_READ, "7-day cash collection forecast", "insights"),
    ("POST", "/api/risk/check", (O, J, S, A, V), "Udhaar risk check for a customer and amount", "insights"),
    ("GET", "/api/staff", BIZ_READ, "Staff discrepancy view (facts only)", "insights"),
    ("POST", "/api/drift/{erp}/check", BIZ_ACT, "Run the ERP drift detector now", "drift"),
    ("GET", "/api/drift", BIZ_READ, "Latest drift results per ERP + cross-ERP comparison", "drift"),
    ("POST", "/api/drift/{erp}/{id}/decide", BIZ_ACT, "accept_erp / retry_writes / investigate / ignore (first decision wins)", "drift"),
    ("POST", "/api/drift/{erp}/{id}/reopen", BIZ_ACT, "Reopen a decided drift item", "drift"),
    ("POST", "/api/recovery/drafts", BIZ_ACT, "Udhaar Recovery Agent: create reminder drafts", "recovery"),
    ("GET", "/api/recovery", BIZ_READ, "Drafts, sent reminders and the outbox", "recovery"),
    ("POST", "/api/recovery/{id}/decide", BIZ_ACT, "Approve (send) or reject a reminder; never sent twice", "recovery"),
    ("POST", "/api/recovery/{id}/reply", BIZ_ACT, "Record the customer's reply (promise tracking)", "recovery"),
    ("GET", "/api/report/morning", BIZ_READ, "Subah ki report preview", "recovery"),
    ("POST", "/api/report/morning/send", BIZ_ACT, "Send the morning report to the owner's inbox", "recovery"),
    ("GET", "/api/network", BIZ_READ, "My network code and links", "network"),
    ("POST", "/api/network/links", BIZ_ACT, "Ask another business to link books (needs their consent)", "network"),
    ("POST", "/api/network/links/{id}/accept", BIZ_ACT, "Accept a link request", "network"),
    ("POST", "/api/network/links/{id}/decline", BIZ_ACT, "Decline a link request", "network"),
    ("POST", "/api/network/links/{id}/revoke", BIZ_ACT, "Revoke a link", "network"),
    ("GET", "/api/network/links/{id}/reconcile", BIZ_READ, "Match both businesses' books (only documents between them)", "network"),
    ("POST", "/api/network/links/{id}/items/{item}/decide", BIZ_ACT, "agree_with_peer / mine_is_right / investigate", "network"),
    ("GET", "/api/guardrails/events", BIZ_READ, "Which guardrail layer stopped what (PII masked)", "guardrails"),
    ("GET", "/api/audit", BIZ_READ, "Audit log of this business", "guardrails"),
    ("GET", "/api/admin/overview", (A, V), "Platform dashboard: every business's health, money found, usage, cost", "admin"),
    ("GET", "/api/admin/dr", (A, V), "Disaster recovery status: both web front doors, DynamoDB PITR, S3 versioning, ERP snapshots", "admin"),
    ("GET", "/api/admin/tenants", (A, V), "All businesses", "admin"),
    ("POST", "/api/admin/tenants", (A,), "Create a business (returns its first owner key once)", "admin"),
    ("GET", "/api/admin/tenants/{tenant}", (A, V), "One business in detail", "admin"),
    ("POST", "/api/admin/tenants/{tenant}/status", (A,), "Suspend or resume a business", "admin"),
    ("POST", "/api/admin/tenants/{tenant}/keys", (A,), "Issue an owner/staff key for a business", "admin"),
    ("GET", "/api/admin/audit", (A, V), "Audit log of a business (?tenant=) or the platform; the read is audited", "admin"),
    ("GET", "/api/admin/guardrails", (A, V), "Guardrail events across businesses", "admin"),
]
PUBLIC = {("GET", "/api/health"), ("POST", "/api/demo/session"), ("GET", "/api/openapi.json"), ("GET", "/api/guardrails/layers")}
_COMPILED = [(m, re.compile("^" + re.sub(r"\{[a-z]+\}", r"([A-Za-z0-9_.:-]+)", p) + "$"), roles, p) for m, p, roles, _, _ in ROUTES]


def allowed_roles(method: str, path: str) -> tuple | None:
    for m, rx, roles, _ in _COMPILED:
        if m == method and rx.match(path):
            return roles
    return None


def openapi() -> dict:
    paths: dict[str, dict] = {}
    for m, p, roles, summary, tag in ROUTES:
        params = [{"name": n, "in": "path", "required": True, "schema": {"type": "string"}} for n in re.findall(r"\{([a-z]+)\}", p)]
        paths.setdefault(p, {})[m.lower()] = {"summary": summary, "tags": [tag], "parameters": params,
                                              "x-roles": list(roles), "security": [{"zariyaKey": []}],
                                              "responses": {"200": {"description": "OK"}, "403": {"description": "role not allowed / conflict"}}}
    for m, p in PUBLIC:
        paths.setdefault(p, {})[m.lower()] = {"summary": "public", "tags": ["public"], "responses": {"200": {"description": "OK"}}}
    return {"openapi": "3.0.3", "info": {"title": "Zariya AI API", "version": "3.0",
                                         "description": "Multi-business agentic ERP layer. Roles per route in x-roles."},
            "components": {"securitySchemes": {"zariyaKey": {"type": "apiKey", "in": "header", "name": "x-zariya-key"}}},
            "paths": paths}


# ------------------------------------------------------------------ handler
def handler(event, context_=None):
    t0 = time.time()
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/")
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    query = event.get("queryStringParameters") or {}
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    try:
        body = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return resp(400, {"error": "invalid json"})
    if not isinstance(body, dict):
        return resp(400, {"error": "body must be a JSON object"})
    if path == "/api/health":
        return resp(200, {"ok": True, "service": "zariya-ai", "version": "3"})
    if path == "/api/openapi.json":
        return resp(200, openapi())
    if path == "/api/guardrails/layers":
        return resp(200, {"layers": policy.LAYERS})
    if method == "POST" and path == "/api/demo/session":
        return _demo_session(event, body, t0)
    key = headers.get("x-zariya-key", "")
    who = resolve(key, headers.get("x-zariya-tenant", ""))
    if not who:
        return resp(401, {"error": "session expired or invalid access key" if key.startswith("zs1.") else "missing or invalid access key"})
    tenant, role = who
    roles = allowed_roles(method, path)
    if roles is None:
        return resp(404, {"error": f"no route {method} {path}"})
    if role not in roles:
        return resp(403, {"error": f"role '{role}' cannot call {method} {path}"})
    is_admin_route = path.startswith("/api/admin/")
    if not is_admin_route and tenant == platform.PLATFORM:
        return resp(400, {"error": "admin key: send x-zariya-tenant: <business id> to act inside a business"})
    actor = f"{tenant}:{role}" if role not in (A, V) else f"platform:{role}"
    st = store()
    profile = platform.get_profile(st, tenant) if tenant != platform.PLATFORM else {}
    context.bind(tenant, role, profile)
    if profile and profile.get("status") == "suspended" and path != "/api/me":
        return resp(403, {"error": "this business is suspended by the platform admin"})
    if role in (A, V) and not is_admin_route and method != "GET":
        st.audit(tenant, actor, "admin.act_in_business", {"method": method, "path": path})
    try:
        out = route(method, path, body, tenant, actor, role, query)
        jlog("api", method=method, path=re.sub(r"/[A-Z]{1,2}\d{14}-[0-9a-f]{8}", "/{id}", path), status=out["statusCode"],
             tenant=tenant, role=role, ms=int((time.time() - t0) * 1000))
        return out
    except (ValueError, KeyError) as e:
        return resp(400, {"error": str(e)[:300]})
    except PermissionError as e:
        status = 409 if str(e).startswith("conflict") else 403
        return resp(status, {"error": str(e)[:400]})
    except Exception as e:  # never leak internals/secrets
        jlog("api.error", path=path, error=type(e).__name__, tenant=tenant)
        return resp(500, {"error": f"internal error ({type(e).__name__})"})
    finally:
        context.add_usage("api_calls", 1, tenant if tenant != platform.PLATFORM else None)
        try:
            platform.flush_usage(st, context.take_usage())
        except Exception:
            pass
        context.reset()


def _demo_session(event: dict, body: dict, t0: float) -> dict:
    """"Demo shuru karein": no key, rate limited per IP. body.business picks a demo business; body.as = "admin" gives
    the read-only multi-business view."""
    ip = event.get("requestContext", {}).get("http", {}).get("sourceIp", "unknown")
    bucket = hashlib.sha256(ip.encode()).hexdigest()[:16]  # the raw IP is never stored
    hour = time.strftime("%Y%m%d%H", time.gmtime())
    try:
        n = store().incr("platform", f"RATE#session#{bucket}#{hour}", 3700)
        total = store().incr("platform", f"RATE#session#all#{hour}", 3700)  # behind a proxy the IP can be shared
        if n > config.DEMO_SESSIONS_PER_IP_HOUR or total > config.DEMO_SESSIONS_PER_HOUR:
            return resp(429, {"error": "too many demo sessions from this network, try again in an hour"})
        if body.get("as") == "admin":
            target = platform.PLATFORM
        else:
            target = body.get("business") if body.get("business") in DEMO_TENANTS else config.DEMO_TENANT
        sess = issue_session(target, config.DEMO_SESSION_SECONDS)
    except PermissionError as e:
        return resp(403, {"error": str(e)})
    store().audit(target, "judge-session", "demo.session_started", {"expires": sess["expires"]})
    jlog("api", method="POST", path="/api/demo/session", status=200, ms=int((time.time() - t0) * 1000))
    return resp(200, sess | {"role": "platform_viewer" if target == platform.PLATFORM else "judge",
                             "businesses": DEMO_TENANTS})


def _settings(tenant: str) -> dict:
    return context.profile().get("settings") or platform.DEFAULT_SETTINGS


def route(method: str, path: str, body: dict, tenant: str, actor: str, role: str = "owner", query: dict | None = None) -> dict:
    st = store()
    m = re.match
    query = query or {}

    if path.startswith("/api/admin/"):
        return admin_route(method, path, body, actor, role, query)

    # ---------- business profile ----------
    if method == "GET" and path == "/api/me":
        p = context.profile()
        return resp(200, {"tenant": tenant, "role": role, "business": p.get("name"), "city": p.get("city"), "kind": p.get("kind"),
                          "erps": context.erps(), "status": p.get("status"), "network_code": p.get("network_code"),
                          "settings": p.get("settings"), "demo": p.get("demo", False)})
    if path == "/api/settings":
        if method == "GET":
            return resp(200, {"settings": _settings(tenant), "defaults": platform.DEFAULT_SETTINGS})
        p = platform.update_profile(st, tenant, body, actor)
        return resp(200, {"settings": p["settings"], "profile": {k: p.get(k) for k in ("name", "city", "kind", "erps", "own_business")}})
    if method == "POST" and path == "/api/keys":
        if body.get("role", "staff") != "staff" and role != A:
            raise PermissionError("owners can issue staff keys; owner keys come from the platform admin")
        k = platform.issue_key(st, tenant, body.get("role", "staff"), str(body.get("label", "staff"))[:60], actor)
        return resp(200, {"key": k, "role": body.get("role", "staff"), "note": "shown once; store it safely"})

    # ---------- ERPs ----------
    if method == "GET" and path == "/api/erps":
        status = registry.credential_status(sm(), config.SECRET_PREFIX, tenant)
        caps = {c["erp"]: c for c in registry.capabilities()}
        return resp(200, {"erps": [s.__dict__ | {"connection": status.get(s.erp, "missing"), "selected": s.erp in context.erps(),
                                                 "capabilities": caps[s.erp]["ops"], "required_creds": registry.REQUIRED_CREDS.get(s.erp, []),
                                                 "self_hosted": s.erp in registry.SELF_HOSTED} for s in registry.skills()]})
    if method == "GET" and path == "/api/erps/capabilities":
        return resp(200, {"adapters": registry.capabilities()})
    if (g := m(r"^/api/erps/([a-z_]+)/connect$", path)) and method == "POST":
        erp = g[1]
        if erp not in registry.ADAPTERS:
            raise ValueError("unknown erp")
        missing = registry.save_credentials(sm(), config.SECRET_PREFIX, tenant, erp, body.get("credentials") or {},
                                            kms_key=os.environ.get("ZARIYA_KMS_KEY_ARN") or None)
        st.audit(tenant, actor, "erp.credentials_saved", {"erp": erp, "missing": missing})  # values never logged
        if missing:
            return resp(200, {"erp": erp, "connection": "incomplete", "missing": missing})
        health = _health(tenant, erp)
        if health.get("ok") and erp not in context.erps():
            platform.update_profile(st, tenant, {"erps": context.erps() + [erp]}, actor)
        return resp(200, {"erp": erp, "connection": "connected" if health.get("ok") else "error", "health": health})
    if (g := m(r"^/api/erps/([a-z_]+)/test$", path)) and method == "POST":
        return resp(200, {"erp": g[1], "health": _health(tenant, g[1])})

    # ---------- migration ----------
    if method == "POST" and path == "/api/uploads":
        import boto3
        name = _safe_name(body["filename"])
        key = f"tenants/{tenant}/uploads/{new_id('U')}/{name}"
        if st.local:  # local dev server accepts the PUT itself
            return resp(200, {"key": key, "url": f"/local-upload/{key}", "headers": {}})
        from botocore.config import Config
        s3 = boto3.client("s3", region_name=config.REGION, config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
        url = s3.generate_presigned_url("put_object", Params={"Bucket": config.BUCKET, "Key": key}, ExpiresIn=600)
        return resp(200, {"key": key, "url": url, "headers": {}})

    if method == "POST" and path == "/api/demo/sample-files":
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
        erps = [e for e in body.get("erps", context.erps()) if e in registry.ADAPTERS]
        if not erps:
            raise ValueError("pick at least one ERP")
        status = {e: "connected" for e in erps} if st.local else registry.credential_status(sm(), config.SECRET_PREFIX, tenant, only=erps)
        missing = [registry.ADAPTERS[e].skill.display_name for e in erps if status.get(e) != "connected"]
        if missing:
            raise ValueError(f"{', '.join(missing)}: account abhi connect nahi hua. ERPs tab mein credentials daal kar Connect karein, phir migrate karein.")
        return _start_job(st, tenant, {"files": files, "erps": erps, "use_llm": body.get("use_llm", True)})

    if method == "POST" and path == "/api/erp-switch":
        src, dst = body.get("from"), body.get("to")
        dst = [dst] if isinstance(dst, str) else (dst or [])
        if src not in registry.ADAPTERS or not dst or any(d not in registry.ADAPTERS for d in dst) or src in dst:
            raise ValueError("from and to must be two different known ERPs")
        if not next(c for c in registry.capabilities() if c["erp"] == src)["erp_switch_source"]:
            raise ValueError(f"{src} cannot be exported yet (needs parties + items reads)")
        st.audit(tenant, actor, "erp_switch.requested", {"from": src, "to": dst})
        return _start_job(st, tenant, {"files": [], "erps": dst, "use_llm": False, "source": f"erp:{src}"})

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
        return _decide_job(st, tenant, g[1], g[2], body, actor)

    # ---------- daily sync ----------
    if method == "POST" and path == "/api/sync/messages":
        from ..sync import propose
        context.add_usage("messages", 1)
        if body.get("photo_key"):
            key = body["photo_key"]
            if not key.startswith(f"tenants/{tenant}/"):
                policy.record(st, tenant, layer="tenant-scope", reason="photo key of another business", actor=actor, source="sync")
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
        sender = str(body.get("sender", "owner"))[:60] if role != S else actor.split(":")[0] + ":staff:" + str(body.get("sender", "staff"))[:40]
        ps = propose(st, tenant, load_master(st, tenant), text=text, sender=sender, insights=_insights(st, tenant), settings=_settings(tenant))
        return resp(200, {"proposals": ps})

    if method == "GET" and path == "/api/sync/proposals":
        rows = st.query(tenant, "PROPOSAL#", limit=50)
        if role == S:  # staff see the queue state, not other people's raw messages
            rows = [{k: r.get(k) for k in ("id", "status", "kind", "summary", "sender", "created", "checks")} for r in rows]
        return resp(200, {"proposals": rows})

    if (g := m(r"^/api/sync/proposals/([A-Za-z0-9-]+)/decide$", path)) and method == "POST":
        from ..sync import decide
        decision = body.get("decision")
        if decision not in ("approve", "reject"):
            raise ValueError("decision must be approve or reject")
        erp = body.get("erp") or context.erps()[0]
        if erp not in registry.ADAPTERS:
            raise ValueError("unknown erp")
        if decision == "reject":
            return resp(200, decide(st, tenant, g[1], "reject", actor))
        links = load_links(st, tenant, erp)
        p = decide(st, tenant, g[1], "approve", actor, adapter=adapter(tenant, erp), links=links, edits=body.get("edits"),
                   confirm=bool(body.get("confirm")))
        save_links(st, tenant, erp, links)
        _remember(st, tenant, p)
        return resp(200, p)

    if method == "GET" and path == "/api/trust":
        from ..sync import trust
        return resp(200, trust(st, tenant))

    # ---------- ask + agent ----------
    if method == "POST" and path == "/api/ask":
        from ..ask import ask
        erp = body.get("erp") or context.erps()[0]
        if erp not in registry.ADAPTERS:
            raise ValueError("unknown erp")
        q = str(body.get("question", ""))[:500]
        if not q.strip():
            raise ValueError("empty question")
        hit = policy.screen_input(q)
        if hit:
            policy.record(st, tenant, layer=hit["layer"], reason=hit["reason"], actor=actor, text=q, source="ask")
            return resp(200, {"answer": "Maaf kijiye, yeh kaam main nahi kar sakta. Zariya ERP ka data kabhi delete ya overwrite nahi karta.",
                              "blocked": hit, "chart": None, "cites": [], "tool": None})
        out = ask(q, adapter(tenant, erp))
        st.audit(tenant, actor, "ask.read", {"erp": erp, "tool": out.get("tool")})
        return resp(200, out)

    if method == "POST" and path == "/api/agent":
        from .. import agent
        ctx = _agent_ctx(st, tenant, role, actor, use_llm=body.get("use_llm", True))
        return resp(200, agent.run(str(body.get("question", "")), ctx))
    if method == "GET" and path == "/api/agent/runs":
        return resp(200, {"runs": st.query(tenant, "AGENT#", limit=20)})
    if method == "GET" and path == "/api/agent/tools":
        from .. import agent
        ctx = _agent_ctx(st, tenant, role, actor)
        return resp(200, {"erps": ctx.erps, "tools": [{"name": n, "risk": t["risk"], "description": t["spec"]["description"]}
                                                      for n, t in agent.registry(ctx).items()]})
    if method == "GET" and path == "/api/memory":
        from .. import agent
        return resp(200, {"facts": agent.memory(st, tenant)})
    if (g := m(r"^/api/memory/([A-Za-z0-9-]+)$", path)) and method == "DELETE":
        from .. import agent
        return resp(200, agent.forget(st, tenant, g[1], actor))

    # ---------- insights ----------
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
        return _decide_finding(st, tenant, g[1], body, actor)

    if method == "GET" and path == "/api/money-found":
        from ..money import money_found
        return resp(200, money_found(st, tenant, _insights(st, tenant)))
    if method == "GET" and path == "/api/forecast":
        from ..money import cash_forecast
        return resp(200, cash_forecast(st, tenant, _insights(st, tenant), days=int(query.get("days") or 7)))
    if method == "POST" and path == "/api/risk/check":
        from ..risk import check_credit_sale
        return resp(200, check_credit_sale(_insights(st, tenant), party_id=body.get("party_id"), name=str(body.get("name", ""))[:80],
                                           new_credit=float(body.get("amount") or 0), settings=_settings(tenant)))
    if method == "GET" and path == "/api/staff":
        from ..staff import staff_view
        return resp(200, staff_view(st, tenant))

    # ---------- drift ----------
    if (g := m(r"^/api/drift/([a-z_]+)/check$", path)) and method == "POST":
        from ..drift import detect
        erp = g[1]
        if erp not in context.erps():
            raise ValueError(f"{erp} is not connected for this business")
        out = detect(st, tenant, erp, adapter(tenant, erp))
        st.audit(tenant, actor, "drift.check", {"erp": erp, "drift_count": out["drift_count"], "drift_amount": out["drift_amount"]})
        return resp(200, out)
    if method == "GET" and path == "/api/drift":
        from ..drift import compare_erps
        res = {e: st.get_blob(tenant, f"drift/{e}.json") for e in context.erps()}
        cross = []
        if query.get("compare") == "1" and len(context.erps()) >= 2:
            erps = [e for e in context.erps() if registry.ADAPTERS[e].receivables is not registry.ERPAdapter.receivables][:2]
            if len(erps) == 2:
                cross = compare_erps({e: adapter(tenant, e).receivables() for e in erps})[:100]
        return resp(200, {"results": res, "cross_erp": cross})
    if (g := m(r"^/api/drift/([a-z_]+)/(D-[0-9a-f]{10})/(decide|reopen)$", path)) and method == "POST":
        from .. import drift
        if g[3] == "reopen":
            return resp(200, drift.reopen(st, tenant, g[1], g[2], actor))
        rec = drift.decide(st, tenant, g[1], g[2], str(body.get("decision")), actor, str(body.get("note", "")))
        if rec["decision"] == "retry_writes":
            rec["retry"] = _retry_writes(st, tenant, g[1])
        return resp(200, rec)

    # ---------- Udhaar Recovery Agent ----------
    if method == "POST" and path == "/api/recovery/drafts":
        from .. import recovery
        ins = _insights(st, tenant)
        if not ins:
            raise ValueError("run a migration first (credit scores come from it)")
        return resp(200, {"drafts": recovery.generate_drafts(st, tenant, ins, context.business_name())})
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
        return resp(200, briefing.build(st, tenant, _insights(st, tenant), context.business_name()))
    if method == "POST" and path == "/api/report/morning/send":
        from .. import briefing
        rep = briefing.build(st, tenant, _insights(st, tenant), context.business_name())
        return resp(200, {"report": rep, "message": briefing.send(st, tenant, rep, actor)})

    # ---------- Zariya Network ----------
    if path.startswith("/api/network"):
        return network_route(st, method, path, body, tenant, actor)

    # ---------- guardrails + audit ----------
    if method == "GET" and path == "/api/guardrails/events":
        return resp(200, {"events": policy.events(st, tenant), "layers": policy.LAYERS})
    if method == "GET" and path == "/api/audit":
        return resp(200, {"audit": st.query(tenant, "AUDIT#", limit=100)})

    return resp(404, {"error": f"no route {method} {path}"})


# ------------------------------------------------------------------ route helpers
def _health(tenant: str, erp: str) -> dict:
    try:
        return adapter(tenant, erp).health()
    except Exception as e:
        return {"ok": False, "error": str(e)[:300]}


def _start_job(st, tenant: str, spec: dict) -> dict:
    job = {"id": new_id("J"), "status": "parsing", "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **spec}
    st.put(tenant, f"JOB#{job['id']}", job)
    if config.STATE_MACHINE_ARN:
        _sfn().start_execution(stateMachineArn=config.STATE_MACHINE_ARN, name=job["id"],
                               input=json.dumps({"tenant": tenant, "job_id": job["id"], "erps": job["erps"]}))
    else:  # local dev: run the parse step inline
        from .worker import handler as worker
        worker({"action": "parse", "tenant": tenant, "job_id": job["id"]})
    return resp(202, {"job_id": job["id"]})


def _decide_job(st, tenant: str, jid: str, decision: str, body: dict, actor: str) -> dict:
    sk = f"JOB#{jid}"
    job = st.get(tenant, sk)
    if not job or job["status"] not in ("awaiting_approval", "planned"):
        raise PermissionError(f"conflict: job is {job['status'] if job else 'missing'}, not waiting for approval")
    if decision == "reject":
        st.audit(tenant, actor, "migration.reject", {"job": job["id"], "plan_hash": job["plan_hash"]})
        if job.get("task_token"):
            _sfn().send_task_failure(taskToken=job["task_token"], error="Rejected", cause="owner rejected the plan")
        new = dict(job, status="rejected")
        new.pop("task_token", None)
        if not st.transition(tenant, sk, ("awaiting_approval", "planned"), new):
            raise PermissionError("conflict: someone decided this plan at the same moment")
        return resp(200, _public(new))
    if body.get("plan_hash") != job["plan_hash"]:
        raise PermissionError("plan changed since you reviewed it: reload and approve again")
    if config.STATE_MACHINE_ARN and not job.get("task_token"):
        raise ValueError("plan is still being prepared: try again in a few seconds")
    new = dict(job, status="executing", approved_hash=job["plan_hash"], approved_by=actor,
               approved_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    if not st.transition(tenant, sk, ("awaiting_approval", "planned"), new):
        raise PermissionError("conflict: this plan was approved or rejected at the same moment")
    st.audit(tenant, actor, "migration.approve", {"job": job["id"], "plan_hash": job["plan_hash"], "erps": job["erps"], "counts": job.get("plan_counts")})
    context.add_usage("approvals", 1)
    if job.get("task_token"):
        _sfn().send_task_success(taskToken=job["task_token"], output=json.dumps({"approved": True}))
    else:  # local dev
        from .worker import handler as worker
        res = []
        for e in job["erps"]:  # same chunk loop as the Step Functions Choice state
            r = {"chunk": 0, "done_ops": 0, "done": False}
            while not r["done"] and r["chunk"] < 40:
                r = worker({"action": "execute", "tenant": tenant, "job_id": job["id"], "erp": e, "chunk": r["chunk"], "done_ops": r["done_ops"]})
            res.append(r)
        worker({"action": "finalize", "tenant": tenant, "job_id": job["id"], "results": res})
    return resp(200, _public(st.get(tenant, sk)))


def _decide_finding(st, tenant: str, fid: str, body: dict, actor: str) -> dict:
    ins = _insights(st, tenant) or {}
    f = next((x for x in ins.get("findings", []) if x["id"] == fid), None)
    if not f:
        raise ValueError("finding not found")
    decision = body.get("decision")
    if decision not in ("bill", "receipt", "keep_books", "use_other", "ignore"):
        raise ValueError("decision must be bill, receipt, keep_books, use_other or ignore")
    out = {"finding": f["id"], "kind": f["kind"], "decision": decision, "by": actor, "status": "decided",
           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if not st.put_new(tenant, f"FINDING#{f['id']}", out):  # first decision wins: no double bill from a double click
        prev = st.get(tenant, f"FINDING#{f['id']}")
        raise PermissionError(f"conflict: already decided '{prev.get('decision')}' by {prev.get('by')}")
    if decision in ("bill", "receipt"):  # becomes a normal pending entry: the ERP write still needs approval
        from ..canonical import Dataset
        from ..sync import proposal_from_doc
        held = Dataset.from_dict(st.get_blob(tenant, "insights/held.json") or {})
        doc = next((d for d in held.sales + held.payments if d.id == f["doc_id"]), None)
        if not doc:
            st.delete(tenant, f"FINDING#{f['id']}")
            raise ValueError("source document not available for this finding")
        kind = "sale" if decision == "bill" else "payment"
        p = proposal_from_doc(st, tenant, held, kind, doc, raw=f["proofs"][0]["raw"] if f["proofs"] else "",
                              channel="leakage-finder", sender="Zariya", reason="Leakage Finder")
        out["proposal"] = p["id"]
        st.put(tenant, f"FINDING#{f['id']}", out)
    st.audit(tenant, actor, "finding.decide", out)
    return resp(200, out)


def _retry_writes(st, tenant: str, erp: str) -> dict:
    """Re-run only the failed writes of the last migration to this ERP (links make it idempotent)."""
    ptr = st.get(tenant, f"BOOKS#written#{erp}")
    if not ptr:
        return {"queued": False, "reason": "no executed migration for this ERP"}
    ev = {"action": "execute", "tenant": tenant, "job_id": ptr["job"], "erp": erp, "chunk": 1, "done_ops": 0}
    if config.WORKER_FUNCTION:
        _lambda().invoke(FunctionName=config.WORKER_FUNCTION, InvocationType="Event", Payload=json.dumps(ev).encode())
        return {"queued": True, "job": ptr["job"]}
    from .worker import handler as worker
    return worker(ev)


def _agent_ctx(st, tenant: str, role: str, actor: str, use_llm: bool = True):
    from ..agent import AgentContext
    connected = [e for e in context.erps() if e in registry.ADAPTERS]
    return AgentContext(st, tenant, role=role, profile=context.profile(), actor=actor,
                        adapter_factory=lambda e: adapter(tenant, e), insights=lambda: _insights(st, tenant),
                        connected=connected, use_llm=use_llm and bool(config.MODELS_STRONG))


def network_route(st, method: str, path: str, body: dict, tenant: str, actor: str) -> dict:
    from .. import network
    m = re.match
    if method == "GET" and path == "/api/network":
        p = context.profile()
        return resp(200, {"network_code": p.get("network_code"), "business": p.get("name"), "links": network.my_links(st, tenant),
                          "sharing": (p.get("settings") or {}).get("network_sharing", True)})
    if method == "POST" and path == "/api/network/links":
        return resp(200, network.request_link(st, tenant, str(body.get("peer_code", "")), str(body.get("my_party_name", "")), actor))
    if (g := m(r"^/api/network/links/(L-[0-9a-f]{10})/(accept|decline|revoke)$", path)) and method == "POST":
        if g[2] == "accept":
            return resp(200, network.accept_link(st, tenant, g[1], str(body.get("my_party_name", "")), actor))
        return resp(200, network.revoke_link(st, tenant, g[1], actor, decline=g[2] == "decline"))
    if (g := m(r"^/api/network/links/(L-[0-9a-f]{10})/reconcile$", path)) and method == "GET":
        return resp(200, network.reconcile_link(st, tenant, g[1]))
    if (g := m(r"^/api/network/links/(L-[0-9a-f]{10})/items/(N-[0-9a-f]{10})/decide$", path)) and method == "POST":
        return resp(200, network.decide_item(st, tenant, g[1], g[2], str(body.get("decision")), actor, str(body.get("note", ""))))
    return resp(404, {"error": f"no route {method} {path}"})


# ------------------------------------------------------------------ platform admin
def admin_route(method: str, path: str, body: dict, actor: str, role: str, query: dict) -> dict:
    st = store()
    m = re.match
    if method == "GET" and path == "/api/admin/overview":
        return resp(200, overview(st))
    if method == "GET" and path == "/api/admin/dr":
        from .. import dr
        return resp(200, dr.status())
    if method == "GET" and path == "/api/admin/tenants":
        return resp(200, {"tenants": platform.list_tenants(st)})
    if method == "POST" and path == "/api/admin/tenants":
        p, key = platform.create_tenant(st, str(body.get("name", "")), actor, city=str(body.get("city", "")),
                                        kind=str(body.get("kind", "distributor")), erps=body.get("erps") or [])
        return resp(200, {"tenant": p, "owner_key": key, "note": "owner key shown once"})
    if (g := m(r"^/api/admin/tenants/([a-z0-9-]+)$", path)) and method == "GET":
        st.audit(g[1], actor, "admin.view_business", {})
        return resp(200, tenant_health(st, platform.get_profile(st, g[1]), deep=True))
    if (g := m(r"^/api/admin/tenants/([a-z0-9-]+)/status$", path)) and method == "POST":
        return resp(200, platform.set_status(st, g[1], str(body.get("status")), actor, str(body.get("reason", ""))))
    if (g := m(r"^/api/admin/tenants/([a-z0-9-]+)/keys$", path)) and method == "POST":
        platform.ensure_profile(st, g[1], actor)
        return resp(200, {"key": platform.issue_key(st, g[1], str(body.get("role", "owner")), str(body.get("label", "admin-issued")), actor),
                          "note": "shown once"})
    if method == "GET" and path == "/api/admin/audit":
        t = query.get("tenant") or platform.PLATFORM
        st.audit(t, actor, "admin.read_audit", {})
        return resp(200, {"tenant": t, "audit": st.query(t, "AUDIT#", limit=200)})
    if method == "GET" and path == "/api/admin/guardrails":
        rows = []
        for p in platform.list_tenants(st):
            rows += [e | {"tenant": p["id"], "business": p["name"]} for e in policy.events(st, p["id"], limit=50)]
        rows.sort(key=lambda e: e["at"], reverse=True)
        return resp(200, {"events": rows[:300], "layers": policy.LAYERS})
    return resp(404, {"error": f"no route {method} {path}"})


def tenant_health(st, p: dict, deep: bool = False) -> dict:
    t = p["id"]
    jobs = st.query(t, "JOB#", limit=5)
    last = jobs[0] if jobs else None
    props = st.query(t, "PROPOSAL#", limit=500)
    pending = sum(1 for x in props if x.get("status") == "pending")
    recs = st.query(t, "RECOVERY#", limit=500)
    guards = policy.events(st, t, limit=200)
    today = time.strftime("%Y-%m-%d")
    ins = (last or {}).get("insights_summary") or next((j.get("insights_summary") for j in jobs if j.get("insights_summary")), {}) or {}
    rec = ins.get("reconcile", {})
    found = round((rec.get("leakage_amount") or 0) + (rec.get("payment_not_in_books_amount") or 0), 2)
    usage = platform.usage(st, t)
    erp_status = registry.credential_status(sm(), config.SECRET_PREFIX, t, only=p.get("erps") or []) if p.get("erps") else {}
    errors = sum((r or {}).get("errors", 0) for r in ((last or {}).get("results") or {}).values())
    problems = []
    if p.get("status") == "suspended":
        problems.append("suspended")
    problems += [f"{e} credentials {s}" for e, s in erp_status.items() if s != "connected"]
    if last and last.get("status") == "failed":
        problems.append("last migration failed")
    if errors:
        problems.append(f"{errors} ERP write errors in last migration")
    warn = []
    if pending > 20:
        warn.append(f"{pending} entries waiting for approval")
    if sum(1 for g in guards if g["at"].startswith(today)) > 10:
        warn.append("many guardrail blocks today")
    health = "red" if problems else ("amber" if warn else "green")
    out = {"id": t, "name": p.get("name"), "city": p.get("city"), "kind": p.get("kind"), "status": p.get("status", "active"),
           "demo": p.get("demo", False), "erps": erp_status, "health": health, "problems": problems, "warnings": warn,
           "last_job": {k: (last or {}).get(k) for k in ("id", "status", "created", "results", "source")} if last else None,
           "pending_approvals": pending, "recovery_drafts": sum(1 for r in recs if r.get("status") == "draft"),
           "reminders_sent": sum(1 for r in recs if r.get("status") == "sent"),
           "money_found": found, "findings": ins.get("findings", {}), "customers": ins.get("credit", {}).get("customers"),
           "overdue": ins.get("credit", {}).get("overdue"), "guardrail_blocks": len(guards), "usage": usage,
           "network_code": p.get("network_code"), "settings": p.get("settings")}
    if deep:
        out["recent_guardrail_events"] = guards[:20]
        out["recent_audit"] = st.query(t, "AUDIT#", limit=30)
    return out


def overview(st) -> dict:
    rows = [tenant_health(st, p) for p in platform.list_tenants(st)]
    total = lambda k: round(sum((r.get(k) or 0) for r in rows), 2)  # noqa: E731
    return {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "totals": {"businesses": len(rows), "active": sum(1 for r in rows if r["status"] == "active"),
                       "health": {h: sum(1 for r in rows if r["health"] == h) for h in ("green", "amber", "red")},
                       "money_found": total("money_found"), "pending_approvals": total("pending_approvals"),
                       "guardrail_blocks": total("guardrail_blocks"),
                       "llm_calls": round(sum(r["usage"]["llm_calls"] for r in rows)),
                       "erp_writes": round(sum(r["usage"]["erp_writes"] for r in rows)),
                       "est_cost_usd_month": round(sum(r["usage"]["est_cost_usd"] for r in rows), 4)},
            "businesses": rows,
            "note": "Cost is an estimate from metered usage; real spend is in AWS Cost Explorer."}


# ------------------------------------------------------------------ small helpers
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
    return context.business_name()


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
