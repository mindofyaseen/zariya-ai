"""One-time setup of the self-hosted ERPs after `terraform apply`:
- Odoo: company name/currency PKR
- ERPNext: setup wizard (if needed) + API key/secret for the integration user
- Stores per-tenant credentials in Secrets Manager (never in git)."""
from __future__ import annotations

import http.cookiejar
import json
import sys
import urllib.parse
import urllib.request

import boto3

sys.path.insert(0, __file__.rsplit("scripts", 1)[0] + "src")
from zariya.adapters.odoo import OdooAdapter  # noqa: E402

REGION, TENANT = "us-east-1", "demo-karachi-traders"
COMPANY = "Al-Noor Traders (FICTIONAL SAMPLE)"


def main(odoo_url: str, erpnext_url: str) -> None:
    sm = boto3.client("secretsmanager", region_name=REGION)
    boot = json.loads(sm.get_secret_value(SecretId="unseen/platform/erp-bootstrap")["SecretString"])

    odoo = {"url": odoo_url, "db": "unseen", "login": "admin", "password": boot["odoo_admin_password"]}
    a = OdooAdapter(odoo)
    a.configure_company(COMPANY)
    print("odoo", a.health())
    sm.put_secret_value(SecretId=f"unseen/tenant/{TENANT}/erp/odoo", SecretString=json.dumps(odoo))

    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    def call(path, data=None):
        body = urllib.parse.urlencode(data).encode() if data else None
        return json.loads(op.open(erpnext_url + path, body, timeout=120).read())
    call("/api/method/login", {"usr": "Administrator", "pwd": boot["erpnext_admin_password"]})
    done = call("/api/method/frappe.client.get_value?doctype=System%20Settings&fieldname=setup_complete&filters=System%20Settings")
    if not done["message"]["setup_complete"]:
        args = {"language": "English", "country": "Pakistan", "timezone": "Asia/Karachi", "currency": "PKR", "full_name": "Demo Owner",
                "email": "owner@example.com", "company_name": COMPANY, "company_abbr": "ANT", "chart_of_accounts": "Standard",
                "fy_start_date": "2026-07-01", "fy_end_date": "2027-06-30", "setup_demo": 0}
        call("/api/method/frappe.desk.page.setup_wizard.setup_wizard.setup_complete", {"args": json.dumps(args)})
        cj.clear()  # the wizard ends the session: log in again
        call("/api/method/login", {"usr": "Administrator", "pwd": boot["erpnext_admin_password"]})
    secret = call("/api/method/frappe.core.doctype.user.user.generate_keys", {"user": "Administrator"})["message"]["api_secret"]
    key = call("/api/method/frappe.client.get_value?doctype=User&fieldname=api_key&filters=Administrator")["message"]["api_key"]
    erp = {"url": erpnext_url, "api_key": key, "api_secret": secret}
    sm.put_secret_value(SecretId=f"unseen/tenant/{TENANT}/erp/erpnext", SecretString=json.dumps(erp))
    print("erpnext keys stored")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
