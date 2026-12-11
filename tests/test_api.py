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
