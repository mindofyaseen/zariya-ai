"""Shared service helpers: ingest files into a Dataset, adapters per tenant, links, master dataset."""
from __future__ import annotations

import json
import logging
import time

from .. import config
from ..adapters import registry
from ..canonical import Dataset
from ..store import Store

log = logging.getLogger("zariya")
log.setLevel(logging.INFO)

_sm = None


def sm():
    global _sm
    if _sm is None:
        import boto3
        _sm = boto3.client("secretsmanager", region_name=config.REGION)
    return _sm


def adapter(tenant: str, erp: str):
    return registry.load(erp, tenant, sm=sm(), prefix=config.SECRET_PREFIX)


def ingest(store: Store, tenant: str, keys: list[str], use_llm: bool = True) -> tuple[Dataset, list[dict]]:
    """S3 keys (tenant-scoped) -> one merged canonical Dataset. Returns (ds, file_reports)."""
    from ..parsers.excel import parse_tables
    from ..parsers.photo import read_photo
    from ..parsers.whatsapp import migrate_chat, parse_chat
    from ..parsers.client_chat import counterpart_from_filename, is_client_chat, migrate_client_chats, read_zip
    from ..reconcile import reconcile
    ds, reports = Dataset(), []
    # books first (they define the clients and the reference numbers), then chats, then photos
    order = {"xlsx": 0, "xlsm": 0, "csv": 0, "zip": 1, "txt": 1}
    keys = sorted(keys, key=lambda k: order.get(k.rsplit(".", 1)[-1].lower(), 2))
    for key in keys:
        raw = store.get_blob(tenant, key, as_json=False)
        if raw is None:
            reports.append({"file": key, "status": "missing"})
            continue
        name = key.rsplit("/", 1)[-1]
        ext = name.rsplit(".", 1)[-1].lower()
        t0 = time.time()
        try:
            if ext in ("xlsx", "xlsm", "csv"):
                parse_tables(name, raw, ds)
                kind = "spreadsheet"
                meta = {}
            elif ext == "zip":
                before = dict(ds.stats)
                files = read_zip(raw)
                cp = counterpart_from_filename(name)  # one exported chat: iPhone zips hold "_chat.txt", the name is on the zip
                if cp and len(files) == 1:
                    files = [(f"WhatsApp Chat with {cp}.txt", files[0][1])]
                migrate_client_chats(files, ds, use_llm=use_llm)
                kind, meta = "whatsapp_chats", {k: ds.stats.get(k, 0) - before.get(k, 0) for k in ds.stats
                                               if isinstance(ds.stats.get(k), (int, float))}
            elif ext == "txt":
                text = raw.decode("utf-8", errors="replace")
                if counterpart_from_filename(name) and is_client_chat(name, parse_chat(text)):
                    migrate_client_chats([(name, text)], ds, use_llm=use_llm)  # 1:1 chat with one customer
                    kind, meta = "whatsapp_client", {}
                else:
                    migrate_chat(name, text, ds, use_llm=use_llm)  # staff/group chat
                    kind, meta = "whatsapp", {}
            elif ext in ("png", "jpg", "jpeg", "webp"):
                _, meta = read_photo(name, raw, ds)
                kind = "photo"
            else:
                reports.append({"file": name, "status": "unsupported"})
                continue
            reports.append({"file": name, "kind": kind, "status": "ok", "ms": int((time.time() - t0) * 1000),
                            **({"transcript": meta.get("transcript", [])[:40], "doc_type": meta.get("doc_type")} if kind == "photo" else {}),
                            **({"stats": meta} if kind == "whatsapp_chats" else {})})
        except Exception as e:
            log.exception("ingest failed")
            reports.append({"file": name, "status": "error", "error": str(e)[:300]})
    # three sources, one truth: match chat/parchi docs to the books, find leakage and mismatches
    ds.stats["reconcile"] = reconcile(ds)
    return ds, reports


def erp_target(a) -> str:
    """Which ERP instance the links point into (server + database/company). If the business connects a
    different instance, or the ERP is restored from an older backup, the old links are no longer valid."""
    return "|".join(str(getattr(a, k, "") or "") for k in ("url", "db", "company_id", "realm_id", "organization_id", "tenant_id"))


def load_links(store: Store, tenant: str, erp: str, target: str | None = None) -> dict:
    links = store.get_blob(tenant, f"links/{erp}.json") or {}
    if target is not None and links:
        saved = (store.get_blob(tenant, f"links/{erp}.target.json") or {}).get("target")
        if saved is not None and saved != target:
            jlog("links_reset", tenant=tenant, erp=erp, reason="ERP instance changed", dropped=len(links))
            return {}
    return links


def save_links(store: Store, tenant: str, erp: str, links: dict, target: str | None = None) -> None:
    store.put_blob(tenant, f"links/{erp}.json", links)
    if target is not None:
        store.put_blob(tenant, f"links/{erp}.target.json", {"target": target})


def load_master(store: Store, tenant: str) -> Dataset:
    d = store.get_blob(tenant, "master/dataset.json")
    return Dataset.from_dict(d) if d else Dataset()


def save_master(store: Store, tenant: str, ds: Dataset) -> None:
    store.put_blob(tenant, "master/dataset.json", ds.to_dict())


def merge_master(master: Dataset, new: Dataset) -> Dataset:
    """Keep the master list of parties/items (for entity resolution in daily sync)."""
    for k, p in new.parties.items():
        master.parties.setdefault(k, p)
    for k, i in new.items.items():
        master.items.setdefault(k, i)
    return master


def jlog(event: str, **kw) -> None:
    """Structured log line. Never pass secrets, phone numbers or raw message text here."""
    log.info(json.dumps({"event": event, **kw}, default=str))
