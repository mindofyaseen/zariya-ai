import re
from zariya.adapters import registry
from zariya.adapters.netsuite import NetSuiteAdapter


def test_all_named_erps_registered():
    for k in ("odoo", "erpnext", "zoho_books", "quickbooks", "xero", "salesforce", "sap_b1", "netsuite", "dynamics_bc"):
        assert k in registry.ADAPTERS, k
        assert k in registry.REQUIRED_CREDS, k


def test_secret_ids_are_tenant_scoped():
    assert registry.secret_id("unseen/tenant", "acme", "odoo") == "unseen/tenant/acme/erp/odoo"


def test_netsuite_oauth_header():
    a = NetSuiteAdapter({"account_id": "123_SB1", "consumer_key": "ck", "consumer_secret": "cs", "token_id": "t", "token_secret": "ts"})
    h = a._auth("GET", "https://123-sb1.suitetalk.api.netsuite.com/services/rest/record/v1/customer?limit=1")
    assert h.startswith("OAuth realm=") and re.search(r'oauth_signature="[^"]+"', h) and "HMAC-SHA256" in h
