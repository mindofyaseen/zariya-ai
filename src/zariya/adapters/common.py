"""Shared helpers for SaaS adapters: OAuth2 refresh with rotation write-back, provenance notes."""
from __future__ import annotations

import base64
import time
from typing import Any, Callable

from . import http


def note(prov, cid: str, aliases: list[str] | None = None, limit: int = 3800) -> str:
    cites = "; ".join(p.cite() if hasattr(p, "cite") else str(p) for p in (prov or [])[:5])
    al = f" Also written as: {', '.join(aliases[:6])}." if aliases else ""
    return f"Created by Zariya AI [{cid}]. Source: {cites}.{al}"[:limit]


class OAuth2:
    """Refresh-token or client-credentials flow. QuickBooks and Xero rotate refresh tokens: the new
    one is handed to `persist` (writes back to Secrets Manager) so the next run still works."""

    def __init__(self, token_url: str, creds: dict, *, basic: bool = True, scope: str | None = None,
                 grant: str = "refresh_token", persist: Callable[[dict], None] | None = None):
        self.token_url, self.creds, self.basic, self.scope, self.grant, self.persist = token_url, creds, basic, scope, grant, persist
        self._tok: str | None = creds.get("access_token") if creds.get("access_token_expires", 0) > time.time() + 60 else None
        self._exp = creds.get("access_token_expires", 0)

    def token(self) -> str:
        if self._tok and self._exp > time.time() + 60:
            return self._tok
        form: dict[str, Any] = {"grant_type": self.grant}
        headers = {}
        if self.grant == "refresh_token":
            form["refresh_token"] = self.creds["refresh_token"]
        if self.scope:
            form["scope"] = self.scope
        if self.basic:
            raw = f"{self.creds['client_id']}:{self.creds['client_secret']}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        else:
            form["client_id"], form["client_secret"] = self.creds["client_id"], self.creds["client_secret"]
        r = http.request("POST", self.token_url, headers=headers, form=form)
        self._tok, self._exp = r["access_token"], time.time() + int(r.get("expires_in", 3600))
        rotated = r.get("refresh_token")
        if rotated and rotated != self.creds.get("refresh_token"):
            self.creds["refresh_token"] = rotated
        self.creds["access_token"], self.creds["access_token_expires"] = self._tok, self._exp
        if self.persist:
            self.persist(dict(self.creds))
        return self._tok
