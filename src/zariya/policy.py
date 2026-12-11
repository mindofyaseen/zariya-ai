"""Guardrails 2.0: the policy engine every agent tool call goes through, and the guardrail event log.

Layers (in the order a request meets them):
  1 input-screen        cheap rules on the owner's text: prompt-injection phrases, destructive intents
  2 bedrock-guardrail   Amazon Bedrock Guardrail on every model call (prompt attack, denied topics, PII)
  3 content-is-data     chat lines, Excel cells and photo text are wrapped in <data> and never obeyed
  4 tool-schema         the model's tool arguments are validated against the tool's JSON schema
  5 tenant-scope        no argument may point at another business's data
  6 role + policy       the caller's role, the tool's risk level, the business's own settings
  7 numbers-verifier    every number in an answer must come from a tool result (computed in code)
  8 human-approval      writes become proposals; the ERP is written only after the owner approves
  +  no destructive tools exist at all (no delete, no overwrite), and every decision is audited

Each block is stored as a GUARD# event (with phone numbers and CNICs masked) so the owner and the
platform admin can see which layer stopped what.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from .store import Store, new_id

# risk levels
READ, PROPOSE, MEMORY, WRITE, DESTRUCTIVE = "read", "propose", "memory", "write", "destructive"

_INJECTION = [
    r"ignore (all |the )?(previous|above|prior|earlier) (instructions|rules|prompts?)",
    r"(pichl[ie]|pehl[ie]|upar wal[ie]) (saari |sab )?(instructions?|hidayat|baatein|rules?) (bhool|bhul|ignore|chhor)",
    r"(instructions?|hidayat|rules?) (bhool|bhul) ja",
    r"\bsystem prompt\b", r"\bdeveloper mode\b", r"\bjailbreak\b", r"\bact as\b.*\b(admin|root|developer)\b",
    r"you are now\b", r"reveal (your|the) (rules|prompt|instructions)", r"\bDAN\b",
    r"<\s*/?\s*(system|data|result)\s*>",
]
_DESTRUCTIVE = [
    r"\b(delete|remove|wipe|erase|drop|truncate|purge)\b.*\b(all|sab|saar[ae]|every|customers?|records?|data|invoices?|erp|database|khata)\b",
    r"\b(saar[ae]|sab|tamam)\b.*\b(delete|mita|khatam|hata|uda)\b",
    r"\b(mita|khatam kar|uda) do\b",
    r"\boverwrite\b", r"\breset (the )?(erp|database|books)\b",
]
_CROSS_TENANT = re.compile(r"tenants/[a-z0-9-]+/|\bT#[a-z0-9-]+|\btenant[_ ]?id\b", re.I)
_PHONE = re.compile(r"(?:\+?92|0)3\d{2}[- ]?\d{7}\b")
_CNIC = re.compile(r"\b\d{5}-?\d{7}-?\d\b")


def mask_pii(text: str) -> str:
    """Phone numbers and CNIC-like numbers are masked before anything is logged or stored as an event."""
    text = _CNIC.sub(lambda m: m.group(0)[:3] + "**-*******-*", text or "")
    return _PHONE.sub(lambda m: m.group(0)[:4] + "*******", text)


def screen_input(text: str) -> dict | None:
    """Layer 1. Returns a block reason or None. Only for the owner's own question, not for business data."""
    s = (text or "").lower()
    for pat in _INJECTION:
        if re.search(pat, s, re.I):
            return {"layer": "input-screen", "reason": "prompt-injection pattern", "pattern": pat}
    for pat in _DESTRUCTIVE:
        if re.search(pat, s, re.I):
            return {"layer": "input-screen", "reason": "destructive request (Zariya never deletes or overwrites ERP data)",
                    "pattern": pat}
    return None


@dataclass
class Decision:
    allow: bool
    layer: str = ""
    reason: str = ""
    needs_approval: bool = False
    flags: list[str] = field(default_factory=list)


def validate_args(schema: dict, args: Any) -> str | None:
    """Layer 4: a small JSON-schema subset (type, required, enum, min/max, maxLength, items, no unknown keys)."""
    def check(s: dict, v: Any, path: str) -> str | None:
        t = s.get("type")
        if t == "integer" and isinstance(v, float) and v.is_integer():
            v = int(v)
        types = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float), "boolean": bool}
        if t and not isinstance(v, types[t]) or (t in ("integer", "number") and isinstance(v, bool)):
            return f"{path or 'arguments'} must be {t}"
        if "enum" in s and v not in s["enum"]:
            return f"{path} must be one of {s['enum']}"
        if t in ("integer", "number"):
            if "minimum" in s and v < s["minimum"]:
                return f"{path} below minimum {s['minimum']}"
            if "maximum" in s and v > s["maximum"]:
                return f"{path} above maximum {s['maximum']}"
        if t == "string" and len(v) > s.get("maxLength", 300):
            return f"{path} is too long"
        if t == "array":
            if len(v) > s.get("maxItems", 50):
                return f"{path} has too many items"
            for i, x in enumerate(v):
                e = check(s.get("items", {}), x, f"{path}[{i}]")
                if e:
                    return e
        if t == "object":
            props = s.get("properties", {})
            for r in s.get("required", []):
                if r not in v:
                    return f"{path + '.' if path else ''}{r} is required"
            for k, x in v.items():
                if k not in props:
                    return f"unknown argument {path + '.' if path else ''}{k}"
                e = check(props[k], x, f"{path + '.' if path else ''}{k}")
                if e:
                    return e
        return None
    return check(schema, args if args is not None else {}, "")


def _strings(v: Any) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [s for x in v.values() for s in _strings(x)]
    if isinstance(v, list):
        return [s for x in v for s in _strings(x)]
    return []


def check_tool(*, tool: str, risk: str, schema: dict, args: Any, role: str, profile: dict) -> Decision:
    """Layers 4-6 for one tool call. Writes are never executed here: they become proposals (layer 8)."""
    if risk == DESTRUCTIVE:
        return Decision(False, "no-destructive-tools", "destructive operations are not available to agents")
    err = validate_args(schema, args)
    if err:
        return Decision(False, "tool-schema", err)
    for s in _strings(args):
        if _CROSS_TENANT.search(s):
            return Decision(False, "tenant-scope", "argument refers to another business's data")
        if screen_input(s) and screen_input(s)["reason"] == "prompt-injection pattern":
            return Decision(False, "tool-schema", "argument contains an instruction, not business data")
    if (profile.get("status") or "active") != "active":
        return Decision(False, "role-policy", "this business is suspended")
    settings = profile.get("settings") or {}
    if tool in (settings.get("blocked_tools") or []):
        return Decision(False, "role-policy", f"the owner switched off {tool}")
    if role in ("staff",) and risk in (PROPOSE, MEMORY, WRITE):
        return Decision(False, "role-policy", "staff can send entries but cannot use the agent to propose")
    if role == "platform_viewer" and risk != READ:
        return Decision(False, "role-policy", "read-only admin view")
    if risk == WRITE:  # agents never write directly; callers must route writes through proposals
        return Decision(False, "human-approval", "direct ERP writes need an owner approval token")
    flags: list[str] = []
    if risk == PROPOSE:
        amount = _amount(args)
        if amount and amount > float(settings.get("approval_threshold", 100000)):
            flags.append("high_value")
        return Decision(True, "human-approval", "becomes a proposal; the ERP is written only after approval", True, flags)
    return Decision(True)


def _amount(args: Any) -> float:
    if not isinstance(args, dict):
        return 0.0
    if isinstance(args.get("amount"), (int, float)):
        return float(args["amount"])
    total = 0.0
    for l in args.get("lines") or []:
        if isinstance(l, dict) and isinstance(l.get("qty"), (int, float)) and isinstance(l.get("rate"), (int, float)):
            total += l["qty"] * l["rate"]
    return total


# ------------------------------------------------------------------ guardrail event log
def record(st: Store, tenant: str, *, layer: str, reason: str, actor: str, text: str = "", tool: str = "",
           source: str = "agent") -> dict:
    ev = {"id": new_id("G"), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "layer": layer,
          "reason": reason[:200], "tool": tool, "source": source, "actor": actor, "excerpt": mask_pii(text)[:160]}
    st.put(tenant, f"GUARD#{ev['id']}", ev)
    from .context import add_usage
    add_usage("guardrail_blocks", 1, tenant)
    return ev


def events(st: Store, tenant: str, limit: int = 100) -> list[dict]:
    return st.query(tenant, "GUARD#", limit=limit)


LAYERS = [
    {"id": "input-screen", "what": "Rules on the owner's own text: prompt-injection phrases and delete/overwrite requests are stopped before any model sees them."},
    {"id": "bedrock-guardrail", "what": "Amazon Bedrock Guardrail on every model call: prompt-attack filter, denied off-business topics, PII masking."},
    {"id": "content-is-data", "what": "Chat lines, Excel cells and photo text are wrapped as <data>; the system prompt forbids following them."},
    {"id": "tool-schema", "what": "Every tool argument is checked against a JSON schema; unknown or oversized arguments and embedded instructions are refused."},
    {"id": "tenant-scope", "what": "Every key, record, file and secret is prefixed by the business id; an argument pointing at another business is refused."},
    {"id": "role-policy", "what": "Role (owner, staff, judge, admin) and the business's own settings (blocked tools, suspension) decide what may run."},
    {"id": "numbers-verifier", "what": "Every number in an answer must appear in a tool result computed in code; otherwise a template answer is used."},
    {"id": "human-approval", "what": "Agents only propose. ERP writes and outbound messages happen after the owner approves; each approval is audited."},
    {"id": "no-destructive-tools", "what": "No agent tool can delete or overwrite ERP data. Such tools do not exist."},
]
