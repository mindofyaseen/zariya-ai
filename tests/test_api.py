import json
from zariya.service import api


def call(method, path, body=None, key="test-key"):
    ev = {"requestContext": {"http": {"method": method}}, "rawPath": path, "headers": {"x-zariya-key": key} if key else {},
          "body": json.dumps(body) if body is not None else ""}
    r = api.handler(ev)
    return r["statusCode"], json.loads(r["body"])


def test_health_and_auth():
    assert call("GET", "/api/health", key=None)[0] == 200
    assert call("GET", "/api/jobs", key="wrong")[0] == 401
    assert call("GET", "/api/jobs", key=None)[0] == 401


def test_job_needs_matching_plan_hash():
    s, f = call("POST", "/api/demo/sample-files", {"only": ["al_noor_messy_books.xlsx", "al_noor_whatsapp_chat.txt"]})
    assert s == 200 and len(f["keys"]) == 2
    s, j = call("POST", "/api/jobs", {"files": f["keys"], "erps": ["odoo"], "use_llm": False})
    assert s == 202
    s, job = call("GET", f"/api/jobs/{j['job_id']}")
    assert job["status"] in ("planned", "awaiting_approval") and job["plan_hash"]
    s, out = call("POST", f"/api/jobs/{j['job_id']}/approve", {"plan_hash": "tampered"})
    assert s == 403
    s, out = call("POST", f"/api/jobs/{j['job_id']}/reject", {})
    assert s == 200
    s, audit = call("GET", "/api/audit")
    assert any("reject" in json.dumps(a) for a in audit["audit"])


def test_tenant_isolation_on_files():
    s, out = call("POST", "/api/jobs", {"files": ["tenants/other-tenant/uploads/x.xlsx"], "use_llm": False})
    assert s == 400


def test_bad_upload_type():
    assert call("POST", "/api/uploads", {"filename": "evil.exe"})[0] == 400


def _session(ip="203.0.113.7"):
    ev = {"requestContext": {"http": {"method": "POST", "sourceIp": ip}}, "rawPath": "/api/demo/session", "headers": {}, "body": "{}"}
    r = api.handler(ev)
    return r["statusCode"], json.loads(r["body"])


def test_judge_session_is_short_lived_and_signed(monkeypatch):
    s, sess = _session()
    assert s == 200 and sess["token"].startswith("zs1.") and sess["tenant"] == api.config.DEMO_TENANT
    assert api.tenant_for(sess["token"]) == api.config.DEMO_TENANT
    assert call("GET", "/api/insights", key=sess["token"])[0] == 200
    tampered = sess["token"].replace(api.config.DEMO_TENANT, "test-tenant")
    assert call("GET", "/api/jobs", key=tampered)[0] == 401  # cannot switch tenant
    monkeypatch.setattr(api.time, "time", lambda: sess["expires"] + 1)
    assert api.tenant_for(sess["token"]) is None  # expired


def test_judge_session_rate_limited(monkeypatch):
    monkeypatch.setattr(api.config, "DEMO_SESSIONS_PER_IP_HOUR", 2)
    codes = [_session("198.51.100.9")[0] for _ in range(3)]
    assert codes == [200, 200, 429]


def test_insights_and_recovery_routes():
    s, ins = call("GET", "/api/insights")
    assert s == 200 and (ins.get("empty") or set(ins["findings"]) >= {"leakage", "mismatch", "payment_not_in_books"})
    s, rec = call("GET", "/api/recovery")
    assert s == 200 and isinstance(rec["items"], list) and isinstance(rec["outbox"], list)
    s, rep = call("GET", "/api/report/morning")
    assert s == 200 and "Subah bakhair" in rep["text"]
    assert call("POST", "/api/findings/F-0000000000/decide", {"decision": "bill"})[0] == 400
