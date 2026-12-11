"""A business's books as Zariya knows them, built from what the owner approved.

  full_books(...)     the whole reconciled history from the latest migration (before cut-over), plus every
                      approved daily entry since. Used by the Zariya Network and staff views.
  written_books(...)  exactly what Zariya wrote to the ERP: the latest executed migration's dataset (after
                      cut-over: opening udhaar + open period) plus approved daily entries. Used by the drift detector.
"""
from __future__ import annotations

from .canonical import Dataset, DocLine, Item, Party, Payment, Provenance, PurchaseDoc, SalesDoc
from .store import Store


def approved_entries(st: Store, tenant: str, limit: int = 2000) -> list[dict]:
    return [p for p in st.query(tenant, "PROPOSAL#", limit=limit) if p.get("status") == "approved"]


def add_proposals(ds: Dataset, proposals: list[dict], erp: str | None = None) -> Dataset:
    """Approved proposals -> canonical documents (only those written to `erp`, if given)."""
    for p in proposals:
        if erp and p.get("erp") != erp:
            continue
        o = p.get("object") or {}
        prov = [Provenance(**pv) for pv in o.get("provenance", [])] or [Provenance("message", p.get("channel", "sync"), p["id"], p.get("raw", "")[:200])]
        if p.get("party"):
            pd = p["party"]
            if pd["id"] not in ds.parties:
                party = Party(pd["name"], roles=pd.get("roles") or ["customer"], phone=pd.get("phone"), city=pd.get("city"))
                party.id = pd["id"]
                ds.parties[party.id] = party
        for iid, it in (p.get("items") or {}).items():
            if iid not in ds.items:
                item = Item(it["name"], uom=it.get("uom", "pcs"), sale_price=it.get("sale_price"))
                item.id = iid
                ds.items[iid] = item
        kind = p.get("kind")
        if kind in ("sale", "purchase"):
            lines = [DocLine(l["item_id"], l["qty"], l["uom"], l["rate"]) for l in p.get("lines", [])]
            cls = SalesDoc if kind == "sale" else PurchaseDoc
            doc = cls(o["party_id"], o["date"], lines, paid=o.get("paid", 0) or 0, provenance=prov)
            doc.flags.append("daily_sync")
            (ds.sales if kind == "sale" else ds.purchases).append(doc)
        elif kind == "payment":
            pay = Payment(o["party_id"], o["date"], float(o["amount"]), o.get("direction", "in"), prov)
            pay.flags.append("daily_sync")
            ds.payments.append(pay)
    return ds


def full_books(st: Store, tenant: str) -> Dataset:
    d = st.get_blob(tenant, "books/full.json")
    ds = Dataset.from_dict(d) if d else Dataset()
    return add_proposals(ds, approved_entries(st, tenant))


def written_books(st: Store, tenant: str, erp: str) -> tuple[Dataset, str | None]:
    """(dataset written to `erp`, job id) or (empty, None) if nothing was migrated to that ERP yet."""
    ptr = st.get(tenant, f"BOOKS#written#{erp}")
    if not ptr:  # migrations finished before the pointer existed: the newest finished job that wrote to this ERP
        job = next((j for j in st.query(tenant, "JOB#", limit=50) if j.get("status") == "done" and erp in (j.get("erps") or [])), None)
        ptr = {"job": job["id"]} if job else None
    if not ptr:
        return add_proposals(Dataset(), approved_entries(st, tenant), erp), None
    d = st.get_blob(tenant, f"jobs/{ptr['job']}/dataset.json")
    ds = Dataset.from_dict(d) if d else Dataset()
    return add_proposals(ds, approved_entries(st, tenant), erp), ptr["job"]


def expected_receivables(ds: Dataset) -> dict[str, dict]:
    """party name -> {amount, party_id, docs}: what each customer should owe if every write landed."""
    out: dict[str, dict] = {}

    def row(pid: str) -> dict:
        name = ds.parties[pid].name if pid in ds.parties else pid
        return out.setdefault(name, {"amount": 0.0, "party_id": pid, "docs": 0})

    for o in ds.openings:
        r = row(o.party_id); r["amount"] += o.amount; r["docs"] += 1
    for s in ds.sales:
        if any(f.startswith("only_in_") for f in s.flags):
            continue
        r = row(s.party_id); r["amount"] += s.total - (s.paid or 0); r["docs"] += 1
    for p in ds.payments:
        if p.direction == "in" and not any(f.startswith("only_in_") for f in p.flags):
            r = row(p.party_id); r["amount"] -= p.amount; r["docs"] += 1
    for v in out.values():
        v["amount"] = round(v["amount"], 2)
    return out
