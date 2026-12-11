"""Tenant-scoped persistence. Every key starts with the tenant id: one tenant can never read
another's rows (pk = "T#<tenant>"). Small records in DynamoDB, blobs (datasets, links) in S3
under tenants/<tenant>/... A local directory backend is used for tests and offline demos."""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

from . import config

_TENANT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,62}$")


def _check(tenant: str) -> str:
    if not _TENANT_RE.match(tenant or ""):
        raise ValueError("invalid tenant id")
    return tenant


def new_id(prefix: str = "") -> str:
    return f"{prefix}{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"


class Store:
    def __init__(self, table: str | None = None, bucket: str | None = None, local_dir: str | None = None):
        self.local = Path(local_dir) if local_dir else None
        if self.local is None:
            import boto3
            self.ddb = boto3.resource("dynamodb", region_name=config.REGION).Table(table or config.TABLE)
            self.s3 = boto3.client("s3", region_name=config.REGION)
            self.bucket = bucket or config.BUCKET

    # ------------------------------------------------------------------ records
    def put(self, tenant: str, sk: str, data: dict) -> None:
        _check(tenant)
        body = json.dumps(data, default=str)
        if self.local:
            p = self.local / tenant / "rec" / (sk.replace("#", "__") + ".json")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")
            return
        self.ddb.put_item(Item={"pk": f"T#{tenant}", "sk": sk, "data": body, "ts": int(time.time())})

    def get(self, tenant: str, sk: str) -> dict | None:
        _check(tenant)
        if self.local:
            p = self.local / tenant / "rec" / (sk.replace("#", "__") + ".json")
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        r = self.ddb.get_item(Key={"pk": f"T#{tenant}", "sk": sk}).get("Item")
        return json.loads(r["data"]) if r else None

    def query(self, tenant: str, prefix: str, limit: int = 200, newest_first: bool = True) -> list[dict]:
        _check(tenant)
        if self.local:
            d = self.local / tenant / "rec"
            pre = prefix.replace("#", "__")
            files = sorted((f for f in d.glob("*.json") if f.name.startswith(pre)), reverse=newest_first) if d.exists() else []
            return [json.loads(f.read_text(encoding="utf-8")) for f in files[:limit]]
        from boto3.dynamodb.conditions import Key
        r = self.ddb.query(KeyConditionExpression=Key("pk").eq(f"T#{tenant}") & Key("sk").begins_with(prefix),
                           ScanIndexForward=not newest_first, Limit=limit)
        return [json.loads(i["data"]) for i in r.get("Items", [])]

    def keys(self, tenant: str, prefix: str, limit: int = 1000) -> list[str]:
        _check(tenant)
        if self.local:
            d = self.local / tenant / "rec"
            pre = prefix.replace("#", "__")
            return [f.stem.replace("__", "#") for f in d.glob("*.json") if f.name.startswith(pre)][:limit] if d.exists() else []
        from boto3.dynamodb.conditions import Key
        out, kw = [], {"KeyConditionExpression": Key("pk").eq(f"T#{tenant}") & Key("sk").begins_with(prefix),
                       "ProjectionExpression": "sk"}
        while len(out) < limit:
            r = self.ddb.query(**kw)
            out += [i["sk"] for i in r.get("Items", [])]
            if "LastEvaluatedKey" not in r:
                break
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        return out[:limit]

    def delete(self, tenant: str, sk: str) -> None:
        _check(tenant)
        if self.local:
            p = self.local / tenant / "rec" / (sk.replace("#", "__") + ".json")
            p.unlink(missing_ok=True)
            return
        self.ddb.delete_item(Key={"pk": f"T#{tenant}", "sk": sk})

    def incr(self, tenant: str, sk: str, ttl_seconds: int) -> int:
        """Atomic counter (rate limits). DynamoDB TTL removes the row after ttl_seconds."""
        _check(tenant)
        if self.local:
            cur = (self.get(tenant, sk) or {}).get("n", 0) + 1
            self.put(tenant, sk, {"n": cur})
            return cur
        r = self.ddb.update_item(Key={"pk": f"T#{tenant}", "sk": sk}, UpdateExpression="ADD n :one SET expires = if_not_exists(expires, :exp)",
                                 ExpressionAttributeValues={":one": 1, ":exp": int(time.time()) + ttl_seconds}, ReturnValues="UPDATED_NEW")
        return int(r["Attributes"]["n"])

    # ------------------------------------------------------------------ blobs
    def put_blob(self, tenant: str, key: str, data: bytes | dict) -> str:
        _check(tenant)
        raw = data if isinstance(data, bytes) else json.dumps(data, default=str).encode()
        full = f"tenants/{tenant}/{key}"
        if self.local:
            p = self.local / full
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw)
        else:
            self.s3.put_object(Bucket=self.bucket, Key=full, Body=raw, ServerSideEncryption="aws:kms")
        return full

    def get_blob(self, tenant: str, key: str, as_json: bool = True) -> Any:
        _check(tenant)
        full = key if key.startswith(f"tenants/{tenant}/") else f"tenants/{tenant}/{key}"
        if not full.startswith(f"tenants/{tenant}/"):
            raise PermissionError("cross-tenant blob access")
        if self.local:
            p = self.local / full
            if not p.exists():
                return None
            raw = p.read_bytes()
        else:
            try:
                raw = self.s3.get_object(Bucket=self.bucket, Key=full)["Body"].read()
            except self.s3.exceptions.NoSuchKey:
                return None
        return json.loads(raw) if as_json else raw

    # ------------------------------------------------------------------ audit (append-only)
    def audit(self, tenant: str, actor: str, action: str, detail: dict | None = None) -> dict:
        """Every approval, ERP write and rejection lands here. Detail must not contain secrets."""
        rec = {"id": new_id("A"), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "actor": actor, "action": action,
               "detail": detail or {}}
        self.put(tenant, f"AUDIT#{rec['id']}", rec)
        return rec


def default_store() -> Store:
    local = os.environ.get("ZARIYA_LOCAL_STORE")
    return Store(local_dir=local) if local else Store()
