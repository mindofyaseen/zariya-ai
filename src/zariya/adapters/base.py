"""ERP Adapter interface. One adapter + one Skill Pack per ERP. Adding an ERP = adding a
module here and registering it; the migration engine, sync agent and ask agent never change."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..canonical import Dataset, Item, OpeningBalance, Party, Payment, PurchaseDoc, SalesDoc, StockLevel

_UOM_MAP = {"units": "pcs", "unit": "pcs", "nos": "pcs", "pcs": "pcs", "pc": "pcs", "piece": "pcs", "carton": "carton", "ctn": "carton",
            "kg": "kg", "dozens": "dozen", "dozen": "dozen", "l": "litre", "litre": "litre", "liter": "litre", "bag": "bag", "box": "box",
            "pack": "pack"}


def _canon_uom(u: str | None) -> str:
    return _UOM_MAP.get(str(u or "").strip().lower(), "pcs")


@dataclass
class ErpRef:
    erp: str
    model: str
    id: str
    url: str = ""
    label: str = ""


@dataclass
class SkillPack:
    """What the ERP Specialist Agent knows about this ERP (shown in UI and used in plans)."""
    erp: str
    display_name: str
    tier: str  # deep | medium | connector | roadmap
    api: str
    auth: str
    mapping: dict[str, str]  # canonical entity -> native model/doctype/endpoint
    required_fields: dict[str, list[str]]
    quirks: list[str] = field(default_factory=list)
    docs: list[str] = field(default_factory=list)
    status_note: str = ""


class ERPAdapter(ABC):
    key: str = ""
    skill: SkillPack
    max_threads: int = 8  # parallel writers this ERP tolerates (document numbering, row locks)

    def __init__(self, creds: dict[str, Any]):
        self.creds = creds

    # ---------------------------------------------------------------- lifecycle
    @abstractmethod
    def health(self) -> dict: ...

    # ---------------------------------------------------------------- writes (canonical -> native)
    @abstractmethod
    def upsert_party(self, p: Party) -> ErpRef: ...

    @abstractmethod
    def upsert_item(self, i: Item) -> ErpRef: ...

    @abstractmethod
    def create_sale(self, d: SalesDoc, party: ErpRef, items: dict[str, ErpRef], live: bool = False) -> ErpRef: ...

    def create_purchase(self, d: PurchaseDoc, party: ErpRef, items: dict[str, ErpRef]) -> ErpRef:
        raise NotImplementedError(f"{self.key}: purchases not supported at this tier")

    @abstractmethod
    def record_payment(self, p: Payment, party: ErpRef) -> ErpRef: ...

    def set_stock(self, s: StockLevel, item: ErpRef) -> ErpRef:
        raise NotImplementedError(f"{self.key}: stock levels not supported at this tier")

    def set_opening(self, o: OpeningBalance, party: ErpRef) -> ErpRef:
        raise NotImplementedError(f"{self.key}: opening balances not supported at this tier")

    # ---------------------------------------------------------------- reads (Ask agent, read-only)
    def receivables(self) -> list[dict]:
        """[{party, amount, ref_url}] outstanding per customer."""
        raise NotImplementedError

    def sales_lines(self) -> list[dict]:
        """[{date, party, item, qty, amount, doc, ref_url}]"""
        raise NotImplementedError

    def stock_levels(self) -> list[dict]:
        """[{item, qty, uom}]"""
        raise NotImplementedError

    def parties(self) -> list[dict]:
        """[{name, roles, phone, city, ref}] customers and suppliers (ERP switch export)."""
        raise NotImplementedError

    def items(self) -> list[dict]:
        """[{name, uom, sale_price, cost_price, ref}] products (ERP switch export)."""
        raise NotImplementedError

    def export_dataset(self, as_of: str) -> "Dataset":
        """ERP badlo: read master data + opening udhaar + stock from THIS ERP into the canonical model, so it can
        be planned, approved and written to another ERP (standard cut-over: master + balances + stock).
        Canonical ids written by Zariya (P-..., I-...) are kept, so the target ERP's records line up with
        earlier migrations instead of being duplicated."""
        from ..canonical import Dataset, Item, OpeningBalance, Party, Provenance, StockLevel
        ds = Dataset()
        src = lambda loc, raw: [Provenance("erp", f"{self.key} (export)", loc, raw[:200], 1.0)]  # noqa: E731
        by_name: dict[str, str] = {}
        for p in self.parties():
            party = Party(p["name"], roles=p.get("roles") or ["customer"], phone=p.get("phone") or None, city=p.get("city") or None,
                          provenance=src(f"party {p.get('ref') or p['name']}", p["name"]))
            if str(p.get("ref") or "").startswith("P-"):
                party.id = p["ref"]
            ds.parties[party.id] = party
            by_name[p["name"].lower()] = party.id
        items_by_name: dict[str, str] = {}
        for i in self.items():
            item = Item(i["name"], uom=_canon_uom(i.get("uom")), sale_price=i.get("sale_price") or None, cost_price=i.get("cost_price") or None,
                        provenance=src(f"item {i.get('ref') or i['name']}", i["name"]))
            if str(i.get("ref") or "").startswith("I-"):
                item.id = i["ref"]
            ds.items[item.id] = item
            items_by_name[i["name"].lower()] = item.id
            if i.get("ref"):
                items_by_name[str(i["ref"]).lower()] = item.id
        if self.supports("stock_levels"):
            for s in self.stock_levels():
                iid = items_by_name.get(str(s["item"]).lower())
                if iid and s["qty"]:
                    ds.stock.append(StockLevel(iid, float(s["qty"]), ds.items[iid].uom, src(f"stock {s['item']}", f"{s['qty']} {s.get('uom', '')}")))
        if self.supports("receivables"):
            for r in self.receivables():
                pid = by_name.get(str(r["party"]).lower())
                if pid and r["amount"] > 0.5:
                    ds.openings.append(OpeningBalance(pid, round(float(r["amount"]), 2), as_of,
                                                      src(f"receivable {r['party']}", f"{r['amount']:.2f} owed as of {as_of}")))
        ds.stats["export"] = {"erp": self.key, "parties": len(ds.parties), "items": len(ds.items), "stock": len(ds.stock),
                              "openings": len(ds.openings), "as_of": as_of}
        return ds

    def supports(self, op: str) -> bool:
        fn = getattr(type(self), op, None)
        base = getattr(ERPAdapter, op, None)
        return fn is not None and fn is not base
