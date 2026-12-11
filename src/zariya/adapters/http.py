"""Minimal HTTP client (stdlib only, Lambda friendly) with timeouts and retry/backoff."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class HttpError(RuntimeError):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"HTTP {status} from {url.split('?')[0]}: {body[:500]}")
        self.status, self.body = status, body


def request(method: str, url: str, *, headers: dict | None = None, params: dict | None = None,
            json_body: Any = None, form: dict | None = None, data: bytes | None = None,
            timeout: float = 30, retries: int = 3) -> Any:
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
    hdrs = {"Accept": "application/json", "User-Agent": "zariya-erp-connector/0.1"}
    hdrs.update(headers or {})
    body = data
    if json_body is not None:
        body = json.dumps(json_body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    elif form is not None:
        body = urllib.parse.urlencode(form).encode()
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    last: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", errors="replace")
                if not raw:
                    return None
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    return raw
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", errors="replace")
            last = HttpError(e.code, txt, url)
            if e.code in (429, 502, 503, 504):
                time.sleep(1.5 * 2 ** attempt)
                continue
            raise last
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            time.sleep(1.5 * 2 ** attempt)
    raise RuntimeError(f"{method} {url.split('?')[0]} failed after {retries} attempts: {last}")
