"""One-time setup of Dolibarr for the fictional retailer tenant (demo-bilal-store):
logs in through the REST API (module Api enabled by the container), takes the integration token, checks
the version, and stores {url, api_key} in Secrets Manager. Nothing is printed except non-secret facts."""
from __future__ import annotations

import json
import sys
import urllib.parse

import boto3

sys.path.insert(0, __file__.rsplit("scripts", 1)[0] + "src")
from zariya.adapters import http  # noqa: E402

REGION, TENANT = "us-east-1", "demo-bilal-store"


def put_secret(sm, name: str, value: dict) -> None:
    try:
        sm.put_secret_value(SecretId=name, SecretString=json.dumps(value))
    except sm.exceptions.ResourceNotFoundException:
        kms = "alias/unseen"
        sm.create_secret(Name=name, SecretString=json.dumps(value), KmsKeyId=kms,
                         Tags=[{"Key": "project", "Value": "unseen"}, {"Key": "env", "Value": "hackathon"}, {"Key": "owner", "Value": "yaseen"}])


def main(url: str) -> None:
    url = url.rstrip("/")
    sm = boto3.client("secretsmanager", region_name=REGION)
    boot = json.loads(sm.get_secret_value(SecretId="unseen/platform/erp-bootstrap")["SecretString"])
    q = urllib.parse.urlencode({"login": "admin", "password": boot["dolibarr_admin_password"], "reset": 0})
    r = http.request("GET", f"{url}/api/index.php/login?{q}")
    token = r["success"]["token"]
    status = http.request("GET", f"{url}/api/index.php/status", headers={"DOLAPIKEY": token})
    print("dolibarr version:", status.get("success", {}).get("dolibarr_version"))
    put_secret(sm, f"unseen/tenant/{TENANT}/erp/dolibarr", {"url": url, "api_key": token})
    print("dolibarr key stored for", TENANT)


if __name__ == "__main__":
    main(sys.argv[1])
