"""Adapter registry: ERP key -> adapter class, and tenant-scoped loading of credentials from
Secrets Manager (`<prefix>/<tenant>/erp/<key>`). Rotated OAuth tokens are written back."""
from __future__ import annotations

import json
from typing import Any

from .base import ERPAdapter, SkillPack
from .dolibarr import DolibarrAdapter
from .dynamics_bc import DynamicsBCAdapter
from .erpnext import ERPNextAdapter
from .netsuite import NetSuiteAdapter
from .odoo import OdooAdapter
from .quickbooks import QuickBooksAdapter
from .sage import SageAdapter
from .salesforce import SalesforceAdapter
from .sap_b1 import SAPB1Adapter
from .tally import TallyAdapter
from .xero import XeroAdapter
from .zoho_books import ZohoBooksAdapter

ADAPTERS: dict[str, type[ERPAdapter]] = {a.key: a for a in (OdooAdapter, ERPNextAdapter, DolibarrAdapter, ZohoBooksAdapter, QuickBooksAdapter,
                                                             XeroAdapter, SageAdapter, TallyAdapter, SalesforceAdapter, SAPB1Adapter,
                                                             NetSuiteAdapter, DynamicsBCAdapter)}
SELF_HOSTED = ("odoo", "erpnext", "dolibarr")

REQUIRED_CREDS: dict[str, list[str]] = {
    "odoo": ["url", "db", "login", "password"],
    "erpnext": ["url", "api_key", "api_secret"],
    "dolibarr": ["url", "api_key"],
    "sage": ["client_id", "client_secret", "refresh_token"],
    "tally": ["url", "company"],
    "zoho_books": ["client_id", "client_secret", "refresh_token", "organization_id", "dc"],
    "quickbooks": ["client_id", "client_secret", "refresh_token", "realm_id", "sandbox"],
    "xero": ["client_id", "client_secret", "refresh_token", "tenant_id"],
    "salesforce": ["instance_url", "client_id", "client_secret"],
    "sap_b1": ["service_layer_url", "company_db", "username", "password"],
    "netsuite": ["account_id", "consumer_key", "consumer_secret", "token_id", "token_secret"],
    "dynamics_bc": ["tenant_id", "client_id", "client_secret", "environment", "company_id"],
}


def skills() -> list[SkillPack]:
    return [a.skill for a in ADAPTERS.values()]


def secret_id(prefix: str, tenant: str, erp: str) -> str:
    if erp not in ADAPTERS:
        raise KeyError(f"unknown ERP {erp}")
    return f"{prefix}/{tenant}/erp/{erp}"


def capabilities() -> list[dict]:
    """Honest capability matrix: which canonical operations each adapter really implements, and its tier."""
    ops = ["upsert_party", "upsert_item", "create_sale", "create_purchase", "record_payment", "set_stock", "set_opening",
           "receivables", "sales_lines", "stock_levels", "parties", "items"]
    out = []
    for k, cls in ADAPTERS.items():
        caps = {op: (getattr(cls, op, None) is not None and getattr(cls, op) is not getattr(ERPAdapter, op, None)) for op in ops}
        out.append({"erp": k, "name": cls.skill.display_name, "tier": cls.skill.tier, "live_tested": cls.skill.tier == "deep",
                    "self_hosted": k in SELF_HOSTED, "ops": caps, "erp_switch_source": caps["parties"] and caps["items"],
                    "agent_tools": [op for op in ("receivables", "sales_lines", "stock_levels") if caps[op]],
                    "status_note": cls.skill.status_note})
    return out


def save_credentials(sm: Any, prefix: str, tenant: str, erp: str, creds: dict, kms_key: str | None = None) -> list[str]:
    """Owner's "connect ERP": validates field names, writes the secret under THIS tenant's prefix (creating it if
    needed). Returns the missing required fields. The values are never logged or returned."""
    sid = secret_id(prefix, tenant, erp)
    allowed = set(REQUIRED_CREDS.get(erp, [])) | {"dc", "sandbox", "instance_url", "environment", "company_id", "realm_id", "tenant_id",
                                                  "organization_id"}
    clean = {k: (str(v)[:2000] if not isinstance(v, bool) else v) for k, v in creds.items() if k in allowed}
    try:
        sm.put_secret_value(SecretId=sid, SecretString=json.dumps(clean))
    except sm.exceptions.ResourceNotFoundException:
        kw = {"KmsKeyId": kms_key} if kms_key else {}
        sm.create_secret(Name=sid, SecretString=json.dumps(clean), **kw,
                         Tags=[{"Key": "project", "Value": "unseen"}, {"Key": "tenant", "Value": tenant}])
    return [f for f in REQUIRED_CREDS.get(erp, []) if clean.get(f) in (None, "")]


def credential_status(sm: Any, prefix: str, tenant: str, only: list[str] | None = None) -> dict[str, str]:
    """connected | missing (secret has no value yet) | incomplete (fields missing). Never returns values."""
    out = {}
    for k, fields in REQUIRED_CREDS.items():
        if only is not None and k not in only:
            continue
        try:
            c = json.loads(sm.get_secret_value(SecretId=secret_id(prefix, tenant, k))["SecretString"])
            out[k] = "connected" if all(f in c and c[f] not in ("", None) for f in fields) else "incomplete"
        except Exception:
            out[k] = "missing"
    return out


def load(erp: str, tenant: str, *, sm: Any, prefix: str) -> ERPAdapter:
    sid = secret_id(prefix, tenant, erp)
    creds = json.loads(sm.get_secret_value(SecretId=sid)["SecretString"])
    cls = ADAPTERS[erp]

    def persist(new: dict) -> None:
        sm.put_secret_value(SecretId=sid, SecretString=json.dumps(new))

    if erp in ("odoo", "erpnext"):
        return cls(creds)  # self-hosted with static credentials: nothing rotates
    return cls(creds, persist=persist)
