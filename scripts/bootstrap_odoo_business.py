"""Give one more business its own Odoo database (created by scripts/erp_host/odoo_new_db.sh):
sets the company name/currency and stores {url, db, login, password} in Secrets Manager under that
business. Nothing secret is printed.
  python scripts/bootstrap_odoo_business.py <tenant> <db> "<Company name>" """
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from zariya.adapters.odoo import OdooAdapter  # noqa: E402

REGION = "us-east-1"


def main(tenant: str, db: str, company: str) -> None:
    sm = boto3.client("secretsmanager", region_name=REGION)
    boot = json.loads(sm.get_secret_value(SecretId="unseen/platform/erp-bootstrap")["SecretString"])
    url = subprocess.run(["terraform", "output", "-raw", "odoo_url"], cwd=ROOT / "infra/terraform/envs/hackathon",
                         capture_output=True, text=True, check=True).stdout.strip()
    creds = {"url": url, "db": db, "login": "admin", "password": boot["odoo_admin_password"]}
    a = OdooAdapter(creds)
    a.configure_company(company)
    print("odoo", db, a.health())
    name = f"unseen/tenant/{tenant}/erp/odoo"
    try:
        sm.put_secret_value(SecretId=name, SecretString=json.dumps(creds))
    except sm.exceptions.ResourceNotFoundException:
        sm.create_secret(Name=name, SecretString=json.dumps(creds), KmsKeyId="alias/unseen",
                         Tags=[{"Key": "project", "Value": "unseen"}, {"Key": "tenant", "Value": tenant}])
    print("stored credentials for", tenant)


if __name__ == "__main__":
    main(*sys.argv[1:4])
