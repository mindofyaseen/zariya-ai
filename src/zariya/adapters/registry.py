"""Adapter registry: ERP key -> adapter class, and tenant-scoped loading of credentials from
Secrets Manager (`<prefix>/<tenant>/erp/<key>`). Rotated OAuth tokens are written back."""
from __future__ import annotations

import json
from typing import Any

from .base import ERPAdapter, SkillPack
from .dynamics_bc import DynamicsBCAdapter
from .erpnext import ERPNextAdapter
from .netsuite import NetSuiteAdapter
from .odoo import OdooAdapter
from .quickbooks import QuickBooksAdapter
from .salesforce import SalesforceAdapter
from .sap_b1 import SAPB1Adapter
from .xero import XeroAdapter
from .zoho_books import ZohoBooksAdapter

ADAPTERS: dict[str, type[ERPAdapter]] = {a.key: a for a in (OdooAdapter, ERPNextAdapter, ZohoBooksAdapter, QuickBooksAdapter, XeroAdapter,
                                                             SalesforceAdapter, SAPB1Adapter, NetSuiteAdapter, DynamicsBCAdapter)}

REQUIRED_CREDS: dict[str, list[str]] = {
    "odoo": ["url", "db", "login", "password"],
    "erpnext": ["url", "api_key", "api_secret"],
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


def credential_status(sm: Any, prefix: str, tenant: str) -> dict[str, str]:
    """connected | missing (secret has no value yet) | incomplete (fields missing). Never returns values."""
    out = {}
    for k, fields in REQUIRED_CREDS.items():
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
        return cls(creds)
    return cls(creds, persist=persist)
