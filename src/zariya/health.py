"""Data-health score (0-100), computed deterministically before and after cleaning."""
from __future__ import annotations

from collections import Counter

from .canonical import Dataset


def score_raw(ds: Dataset) -> dict:
    """'Before' score: how messy the source was, derived from the X-ray findings."""
    k = Counter(x.kind for x in ds.xray)
    n_records = max(1, len(ds.parties) + len(ds.items) + len(ds.sales) + len(ds.purchases) + len(ds.payments) + len(ds.stock))
    dup = k["merge_party"] + k["merge_item"]
    issues = {
        "duplicates": dup,
        "unreadable_numbers": k["number"],
        "inconsistent_units": k["unit"],
        "missing_fields": k["missing"],
        "date_problems": k["date"],
        "amount_mismatches": k["check"],
        "messy_names_phones": k["name"] + k["phone"],
    }
    weighted = dup * 3 + k["number"] * 1 + k["unit"] * 1 + k["missing"] * 2 + k["date"] * 2 + k["check"] * 3 + (k["name"] + k["phone"]) * 0.5
    score = max(0, round(100 - 100 * weighted / (weighted + n_records * 2)))
    return {"score": score, "issues": issues, "records": n_records}


def score_clean(ds: Dataset) -> dict:
    """'After' score: what is still incomplete in the canonical data."""
    parties = list(ds.parties.values())
    missing_phone = sum(1 for p in parties if not p.phone)
    unknown = sum(1 for p in parties if p.name.startswith("Unknown")) + sum(1 for i in ds.items.values() if i.name.startswith("Unknown"))
    zero_rate = sum(1 for s in ds.sales for l in s.lines if not l.rate)
    flagged = sum(1 for x in ds.xray if x.kind in ("check", "missing"))
    total = max(1, len(parties) + len(ds.items) + sum(len(s.lines) for s in ds.sales))
    penalty = missing_phone * 0.5 + unknown * 3 + zero_rate * 2 + flagged * 0.5
    score = max(0, min(100, round(100 - 100 * penalty / (total * 2))))
    return {"score": score, "remaining": {"customers_without_phone": missing_phone, "unknown_names": unknown,
                                          "lines_without_price": zero_rate, "flagged_for_review": flagged}}
