"""ERP Adapter interface. One adapter + one Skill Pack per ERP. Adding an ERP = adding a
module here and registering it; the migration engine, sync agent and ask agent never change."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..canonical import Item, OpeningBalance, Party, Payment, PurchaseDoc, SalesDoc, StockLevel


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

    def supports(self, op: str) -> bool:
        fn = getattr(type(self), op, None)
        base = getattr(ERPAdapter, op, None)
        return fn is not None and fn is not base
