"""Per-request context: which business (tenant) and role a request runs as, that business's profile,
and the usage counters it builds up (flushed to the tenant's meter at the end of the request).

Lambda runs one request at a time per container, but writer threads exist, so this uses contextvars
with a module fallback instead of mutating config globals."""
from __future__ import annotations

import contextvars
import threading
from typing import Any

from . import config

_tenant: contextvars.ContextVar[str] = contextvars.ContextVar("zariya_tenant", default="")
_role: contextvars.ContextVar[str] = contextvars.ContextVar("zariya_role", default="")
_profile: contextvars.ContextVar[dict | None] = contextvars.ContextVar("zariya_profile", default=None)
_usage_lock = threading.Lock()
_usage: dict[str, dict[str, float]] = {}


def bind(tenant: str, role: str = "owner", profile: dict | None = None) -> None:
    _tenant.set(tenant)
    _role.set(role)
    _profile.set(profile)


def reset() -> None:
    """End of a request: the next request in this container starts with no business bound."""
    bind("", "", None)


def tenant() -> str:
    return _tenant.get()


def role() -> str:
    return _role.get()


def profile() -> dict:
    return _profile.get() or {}


def own_business_names() -> list[str]:
    """Names on the business's own letterhead (a parchi WE issued is a sale). Profile first, env as fallback."""
    names = [n for n in profile().get("own_business", []) if n]
    if profile().get("name") and profile()["name"] not in names:
        names.append(profile()["name"])
    return names or list(config.OWN_BUSINESS_NAMES)


def business_name() -> str:
    return profile().get("name") or (config.OWN_BUSINESS_NAMES or ["Al-Noor Traders"])[0]


def erps() -> list[str]:
    return list(profile().get("erps") or config.DEFAULT_ERPS)


def add_usage(counter: str, n: float = 1, tenant_id: str | None = None) -> None:
    """Counted in memory (thread safe); `flush_usage` writes it once per request."""
    t = tenant_id or tenant()
    if not t or not n:
        return
    with _usage_lock:
        bucket = _usage.setdefault(t, {})
        bucket[counter] = bucket.get(counter, 0) + n


def take_usage() -> dict[str, dict[str, float]]:
    with _usage_lock:
        out = {t: dict(v) for t, v in _usage.items() if v}
        _usage.clear()
    return out


def snapshot() -> dict[str, Any]:
    return {"tenant": tenant(), "role": role(), "business": business_name()}
