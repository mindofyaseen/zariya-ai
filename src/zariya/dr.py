"""Disaster recovery status (read-only, admin): is every layer of Zariya AI recoverable right now?

Layers and how each recovers (runbook: docs/DISASTER_RECOVERY.md):
  web front door   two independent doors: AWS Amplify Hosting (primary) and S3 + CloudFront (standby),
                   both serve the same build and proxy /api to the same API Gateway
  app data         DynamoDB point-in-time recovery (any second of the last 35 days) + deletion protection
  files            S3 versioning (uploads, exports, reports) with KMS
  self-hosted ERPs Data Lifecycle Manager: daily EBS snapshot of the ERP host, last 7 kept
  infrastructure   all of it is Terraform: a lost resource is re-created with `terraform apply`
Every check is a cheap describe call; nothing here changes anything."""
from __future__ import annotations

import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import boto3

from . import config

TARGETS = {  # recovery objectives we commit to for the hackathon setup
    "web": {"rpo": "0 (same build in both doors)", "rto": "~1 min (switch URL / DNS)"},
    "app_data": {"rpo": "~5 min (PITR)", "rto": "~20-40 min (restore to new table, repoint)"},
    "files": {"rpo": "0 (every version kept)", "rto": "minutes (restore a version)"},
    "erp_host": {"rpo": "24 h (daily snapshot)", "rto": "~20-30 min (launch from snapshot, move Elastic IP)"},
    "infrastructure": {"rpo": "0 (code in git)", "rto": "~30 min (terraform apply)"},
}


def _front_doors() -> list[dict]:
    doors = [d.split("=", 1) for d in os.environ.get("ZARIYA_FRONT_DOORS", "").split(",") if "=" in d]

    def check(d):
        name, url = d
        t0 = time.time()
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/api/health", timeout=4) as r:
                ok = r.status == 200
        except Exception:  # a door being down is exactly what we report
            ok = False
        return {"name": name, "url": url, "ok": ok, "ms": int((time.time() - t0) * 1000)}

    with ThreadPoolExecutor(4) as ex:
        return list(ex.map(check, doors))


def _safe(fn):
    try:
        return fn()
    except Exception as e:  # report, never fail the whole page
        return {"ok": False, "error": type(e).__name__}


def status() -> dict:
    region = config.REGION
    ddb, s3, ec2 = (boto3.client(s, region_name=region) for s in ("dynamodb", "s3", "ec2"))

    def table():
        d = ddb.describe_continuous_backups(TableName=config.TABLE)["ContinuousBackupsDescription"]
        p = d.get("PointInTimeRecoveryDescription", {})
        prot = ddb.describe_table(TableName=config.TABLE)["Table"].get("DeletionProtectionEnabled", False)
        return {"ok": p.get("PointInTimeRecoveryStatus") == "ENABLED", "pitr": p.get("PointInTimeRecoveryStatus"),
                "earliest_restore": str(p.get("EarliestRestorableDateTime", "")), "latest_restore": str(p.get("LatestRestorableDateTime", "")),
                "deletion_protection": prot}

    def files():
        v = s3.get_bucket_versioning(Bucket=config.BUCKET).get("Status")
        return {"ok": v == "Enabled", "versioning": v}

    def erp_host():
        snaps = ec2.describe_snapshots(OwnerIds=["self"], Filters=[{"Name": "tag:backup", "Values": ["dlm-daily"]}])["Snapshots"]
        snaps.sort(key=lambda s: s["StartTime"], reverse=True)
        last = snaps[0] if snaps else None
        return {"ok": bool(last and last["State"] == "completed"), "snapshots": len(snaps),
                "latest": str(last["StartTime"]) if last else None, "latest_state": last["State"] if last else None,
                "schedule": "daily 03:00 PKT, keep 7",
                "note": None if last else "first snapshot is taken at the next 03:00 PKT window"}

    doors = _front_doors()
    layers = {"web": {"ok": any(d["ok"] for d in doors), "doors": doors,
                      "standby_ready": sum(d["ok"] for d in doors) >= 2},
              "app_data": _safe(table), "files": _safe(files), "erp_host": _safe(erp_host),
              "infrastructure": {"ok": True, "how": "Terraform in infra/terraform, remote state in S3 with locking"}}
    for k, v in layers.items():
        v.update(TARGETS[k])
    return {"ok": all(v.get("ok") for v in layers.values()), "layers": layers, "runbook": "docs/DISASTER_RECOVERY.md",
            "not_covered": "Whole-region outage: cross-region copies (snapshots, DynamoDB global table) are on the roadmap; they add cost."}
