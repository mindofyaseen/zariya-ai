"""Multi-business platform: tenant registry, access keys with roles, settings, and usage metering.

Records live in the store's `platform` partition (pk T#platform):
  TENANT#<id>      business profile (name, own letterhead names, ERPs, settings, status, network code)
  KEY#<sha256>     an access key, stored hashed only: {tenant, role, label}
  NETCODE#<code>   network code -> tenant (so businesses find each other without listing all tenants)
Usage counters live in each tenant's own partition: USAGE#<yyyymm>#<counter>.

Roles
  owner            runs the business: approves, connects ERPs, changes settings
  staff            sends entries (messages/photos) and sees the queue; cannot approve or read money totals
  judge            the "Demo shuru karein" session: like owner on the demo businesses, cannot change settings/keys/ERP creds
  platform_admin   Zariya operator: all businesses, create/suspend, keys; every cross-business read is audited
  platform_viewer  read-only admin view (judges can see the multi-business dashboard)
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from typing import Any

from . import config
from .store import Store

PLATFORM = "platform"
ROLES = ("owner", "staff", "judge", "platform_admin", "platform_viewer")
ADMIN_ROLES = ("platform_admin", "platform_viewer")

DEFAULT_SETTINGS: dict[str, Any] = {
    "shadow_mode": True,             # agents only propose; nothing reaches the ERP without approval
    "approval_threshold": 100000,    # Rs: above this an entry is "high value" (never auto-approved, needs explicit ack)
    "credit_terms_days": 15,
    "risk_alerts": True,             # warn before a new credit sale to a C/D customer
    "agent_max_steps": 6,
    "blocked_tools": [],             # owner can switch off agent tools (e.g. propose_payment)
    "network_sharing": True,         # allow Zariya Network links (each link still needs both owners' consent)
}

# Fictional demo businesses (SAMPLE DATA). The distributor exists since Phase 1; the retailer is its customer.
DEMO_PROFILES: dict[str, dict] = {
    "demo-karachi-traders": {"name": "Al-Noor Traders", "own_business": ["Al-Noor Traders", "Al Noor Traders"],
                             "city": "Karachi", "kind": "distributor", "erps": ["odoo", "erpnext"], "demo": True},
    "demo-bilal-store": {"name": "Bilal Malik General Store", "own_business": ["Bilal Malik General Store", "Bilal General Store"],
                         "city": "Karachi (Shah Faisal)", "kind": "retailer", "erps": ["dolibarr"], "demo": True},
    "demo-madina-electric": {"name": "Madina Electric Store", "own_business": ["Madina Electric Store", "Madina Electric"],
                             "city": "Lahore (Hall Road)", "kind": "distributor", "erps": ["odoo"], "demo": True},
}

_SLUG = re.compile(r"[^a-z0-9]+")


def _hash(key: str) -> str:
    return hashlib.sha256(("zariya-key|" + key).encode()).hexdigest()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def slug(name: str) -> str:
    s = _SLUG.sub("-", name.lower()).strip("-")[:40] or "business"
    return s if len(s) >= 3 else s + "-biz"


def network_code(tenant: str) -> str:
    return "ZN-" + hashlib.sha1(tenant.encode()).hexdigest()[:6].upper()


# ------------------------------------------------------------------ profiles
def get_profile(st: Store, tenant: str) -> dict:
    """Stored profile, else the built-in demo profile, else a minimal one from env (older deployments)."""
    p = st.get(PLATFORM, f"TENANT#{tenant}")
    if p:
        p["settings"] = {**DEFAULT_SETTINGS, **(p.get("settings") or {})}
        return p
    base = DEMO_PROFILES.get(tenant) or {"name": (config.OWN_BUSINESS_NAMES or [tenant])[0],
                                         "own_business": list(config.OWN_BUSINESS_NAMES), "erps": list(config.DEFAULT_ERPS)}
    return {"id": tenant, "status": "active", "created": "", "network_code": network_code(tenant),
            "settings": dict(DEFAULT_SETTINGS), **base}


def ensure_profile(st: Store, tenant: str, actor: str = "system") -> dict:
    """Materialise the profile in the registry (idempotent)."""
    p = get_profile(st, tenant)
    if not st.get(PLATFORM, f"TENANT#{tenant}"):
        p["created"] = p.get("created") or _now()
        if st.put_new(PLATFORM, f"TENANT#{tenant}", p):
            st.put(PLATFORM, f"NETCODE#{p['network_code']}", {"tenant": tenant})
            st.audit(PLATFORM, actor, "tenant.registered", {"tenant": tenant, "name": p["name"]})
    return p


def create_tenant(st: Store, name: str, actor: str, *, city: str = "", kind: str = "distributor",
                  erps: list[str] | None = None, own_business: list[str] | None = None) -> tuple[dict, str]:
    """New business + its first owner key (returned once, stored hashed)."""
    from .adapters import registry
    name = (name or "").strip()[:80]
    if len(name) < 3:
        raise ValueError("business name is too short")
    erps = [e for e in (erps or []) if e in registry.ADAPTERS]
    base = slug(name)
    tenant = base
    for i in range(2, 50):
        if not st.get(PLATFORM, f"TENANT#{tenant}") and tenant not in DEMO_PROFILES:
            break
        tenant = f"{base}-{i}"
    p = {"id": tenant, "name": name, "own_business": own_business or [name], "city": city[:40], "kind": kind[:20],
         "erps": erps, "status": "active", "created": _now(), "network_code": network_code(tenant),
         "settings": dict(DEFAULT_SETTINGS), "demo": False}
    if not st.put_new(PLATFORM, f"TENANT#{tenant}", p):
        raise ValueError("business id already taken, try again")
    st.put(PLATFORM, f"NETCODE#{p['network_code']}", {"tenant": tenant})
    key = issue_key(st, tenant, "owner", f"first owner key ({actor})", actor)
    st.audit(PLATFORM, actor, "tenant.created", {"tenant": tenant, "name": name, "erps": erps})
    st.audit(tenant, actor, "tenant.created", {"name": name})
    return p, key


def list_tenants(st: Store) -> list[dict]:
    rows = st.query(PLATFORM, "TENANT#", limit=1000, newest_first=False)
    seen = {r["id"] for r in rows}
    for t in DEMO_PROFILES:  # demo businesses show up even before their first request
        if t not in seen:
            rows.append(get_profile(st, t))
    for r in rows:
        r["settings"] = {**DEFAULT_SETTINGS, **(r.get("settings") or {})}
    return rows


def update_profile(st: Store, tenant: str, patch: dict, actor: str) -> dict:
    """Owner/admin edits. Only known fields; settings are type-checked against the defaults."""
    p = ensure_profile(st, tenant, actor)
    before = json.loads(json.dumps(p))
    for k in ("name", "city", "kind"):
        if k in patch and isinstance(patch[k], str) and patch[k].strip():
            p[k] = patch[k].strip()[:80]
    if isinstance(patch.get("own_business"), list):
        p["own_business"] = [str(x)[:80] for x in patch["own_business"][:5] if str(x).strip()]
    if isinstance(patch.get("erps"), list):
        from .adapters import registry
        p["erps"] = [e for e in patch["erps"] if e in registry.ADAPTERS][:6]
    for k, v in (patch.get("settings") or {}).items():
        if k not in DEFAULT_SETTINGS:
            raise ValueError(f"unknown setting {k}")
        want = type(DEFAULT_SETTINGS[k])
        if want is int and isinstance(v, (int, float)) and not isinstance(v, bool):
            v = int(v)
        if not isinstance(v, want):
            raise ValueError(f"setting {k} must be {want.__name__}")
        if k == "agent_max_steps":
            v = max(1, min(10, v))
        if k == "approval_threshold":
            v = max(0, v)
        p["settings"][k] = v
    st.put(PLATFORM, f"TENANT#{tenant}", p)
    st.audit(tenant, actor, "settings.update", {"before": _diffable(before), "after": _diffable(p)})
    return p


def set_status(st: Store, tenant: str, status: str, actor: str, reason: str = "") -> dict:
    if status not in ("active", "suspended"):
        raise ValueError("status must be active or suspended")
    p = ensure_profile(st, tenant, actor)
    p["status"] = status
    st.put(PLATFORM, f"TENANT#{tenant}", p)
    st.audit(PLATFORM, actor, f"tenant.{status}", {"tenant": tenant, "reason": reason[:200]})
    st.audit(tenant, actor, f"tenant.{status}", {"reason": reason[:200]})
    return p


def _diffable(p: dict) -> dict:
    return {k: p.get(k) for k in ("name", "own_business", "erps", "settings", "status")}


# ------------------------------------------------------------------ keys
def issue_key(st: Store, tenant: str, role: str, label: str, actor: str) -> str:
    if role not in ROLES or role in ADMIN_ROLES or role == "judge":
        raise ValueError("a business key can be owner or staff")
    raw = f"zk_{tenant[:12]}_{secrets.token_urlsafe(24)}"
    st.put(PLATFORM, f"KEY#{_hash(raw)}", {"tenant": tenant, "role": role, "label": label[:80], "created": _now(),
                                           "by": actor, "status": "active"})
    st.audit(tenant, actor, "key.issued", {"role": role, "label": label[:80]})
    return raw


def resolve_key(st: Store, raw: str) -> tuple[str, str] | None:
    if not raw or not raw.startswith("zk_"):
        return None
    k = st.get(PLATFORM, f"KEY#{_hash(raw)}")
    if not k or k.get("status") != "active":
        return None
    return k["tenant"], k["role"]


def tenant_for_code(st: Store, code: str) -> str | None:
    code = (code or "").strip().upper()
    r = st.get(PLATFORM, f"NETCODE#{code}")
    if r:
        return r["tenant"]
    for t in DEMO_PROFILES:  # demo businesses that have not been registered yet
        if network_code(t) == code:
            ensure_profile(st, t)
            return t
    return None


# ------------------------------------------------------------------ usage metering
USAGE_COUNTERS = ("api_calls", "llm_calls", "llm_tokens_in", "llm_tokens_out", "erp_writes", "messages", "agent_runs",
                  "guardrail_blocks", "approvals")
# Rough list prices (USD) used only for an *estimate* on the admin screen; real cost is in AWS Cost Explorer.
PRICE_PER_1K_TOKENS_IN, PRICE_PER_1K_TOKENS_OUT = 0.0008, 0.0032
PRICE_PER_API_CALL = 0.0000035  # API Gateway + Lambda, order of magnitude


def flush_usage(st: Store, usage: dict[str, dict[str, float]]) -> None:
    month = time.strftime("%Y%m")
    for tenant, counters in usage.items():
        for name, n in counters.items():
            try:
                st.incr_by(tenant, f"USAGE#{month}#{name}", int(round(n)), ttl_seconds=400 * 86400)
            except Exception:
                pass  # metering must never fail a request
        emf(tenant, counters)


def emf(tenant: str, counters: dict[str, float]) -> None:
    """CloudWatch Embedded Metric Format: per-business metrics without extra API calls (namespace Zariya)."""
    names = [k for k in counters if k in USAGE_COUNTERS]
    if not names:
        return
    print(json.dumps({"_aws": {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [
        {"Namespace": "Zariya", "Dimensions": [["tenant"]], "Metrics": [{"Name": n, "Unit": "Count"} for n in names]}]},
        "tenant": tenant, **{n: counters[n] for n in names}}))


def usage(st: Store, tenant: str, month: str | None = None) -> dict:
    month = month or time.strftime("%Y%m")
    out = {c: 0 for c in USAGE_COUNTERS}
    for row_key in st.keys(tenant, f"USAGE#{month}#", limit=100):
        name = row_key.rsplit("#", 1)[-1]
        out[name] = (st.get_counter(tenant, row_key) or 0)
    cost = (out["llm_tokens_in"] / 1000 * PRICE_PER_1K_TOKENS_IN + out["llm_tokens_out"] / 1000 * PRICE_PER_1K_TOKENS_OUT
            + out["api_calls"] * PRICE_PER_API_CALL)
    return {"month": month, **out, "est_cost_usd": round(cost, 4)}
