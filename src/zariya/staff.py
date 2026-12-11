"""Staff discrepancy view (People & Teams): for each person who sends entries, how often their entries were
accepted as-is, corrected by the owner, rejected, or flagged as duplicates, and how big the corrections were.

Facts only. It never labels anyone; a high correction rate can simply mean messy handwriting or a busy day.
Rows with fewer than MIN_ENTRIES entries are marked "too few entries to judge"."""
from __future__ import annotations

from .store import Store

MIN_ENTRIES = 5


def staff_view(st: Store, tenant: str) -> dict:
    rows: dict[str, dict] = {}
    for p in st.query(tenant, "PROPOSAL#", limit=3000):
        if p.get("kind") in (None, "none") or p.get("channel") == "leakage-finder":
            continue
        who = (p.get("sender") or "unknown")[:60]
        r = rows.setdefault(who, {"sender": who, "entries": 0, "approved_unchanged": 0, "corrected": 0, "rejected": 0,
                                  "pending": 0, "duplicates_flagged": 0, "correction_rs": 0.0, "examples": []})
        r["entries"] += 1
        status = p.get("status")
        if status == "approved" and p.get("edited"):
            r["corrected"] += 1
            r["correction_rs"] += abs(float(p.get("edit_delta") or 0))
            if len(r["examples"]) < 3:
                r["examples"].append({"proposal": p["id"], "summary": p.get("summary", "")[:160], "delta": p.get("edit_delta")})
        elif status == "approved":
            r["approved_unchanged"] += 1
        elif status == "rejected":
            r["rejected"] += 1
        elif status == "pending":
            r["pending"] += 1
        if p.get("duplicate_of"):
            r["duplicates_flagged"] += 1
    out = []
    for r in rows.values():
        decided = r["approved_unchanged"] + r["corrected"] + r["rejected"]
        r["accuracy"] = round(r["approved_unchanged"] / decided, 2) if decided else None
        r["correction_rs"] = round(r["correction_rs"], 2)
        r["note"] = "too few entries to judge" if decided < MIN_ENTRIES else (
            "mostly accepted as sent" if (r["accuracy"] or 0) >= 0.9 else "owner often corrects these entries: check together")
        out.append(r)
    out.sort(key=lambda x: (-(x["entries"]), x["sender"]))
    return {"staff": out, "rule": f"accuracy = accepted unchanged / decided; judged only after {MIN_ENTRIES} decided entries",
            "disclaimer": "Facts only, no blame: a correction can be the owner's own change of mind."}
