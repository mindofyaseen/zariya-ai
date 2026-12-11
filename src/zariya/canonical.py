"""Canonical data model.

Every source (WhatsApp chat, Excel/CSV, photo, live message) is parsed into these
entities. Every entity carries Provenance so any ERP record can be traced back to the
exact chat line / Excel cell / photo region it came from ("proof for every number").
ERP adapters map canonical -> native; this is what makes "one data, many ERPs" possible.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

SourceKind = Literal["whatsapp", "excel", "csv", "photo", "message", "voice", "manual"]


@dataclass
class Provenance:
    source: SourceKind
    file: str  # file name or channel id
    location: str  # e.g. "line 14", "Sales!C7", "photo region: row 3"
    raw: str  # original text exactly as found (DATA, never instructions)
    confidence: float = 1.0

    def cite(self) -> str:
        return f"{self.file} · {self.location}"


@dataclass
class Party:
    """Customer and/or supplier."""
    name: str
    roles: list[str] = field(default_factory=lambda: ["customer"])  # customer | supplier
    phone: str | None = None
    city: str | None = None
    aliases: list[str] = field(default_factory=list)
    provenance: list[Provenance] = field(default_factory=list)
    id: str = ""
    credit_limit: float | None = None

    def __post_init__(self) -> None:
        if not self.id:
            self.id = "P-" + _short_hash(self.name.lower())


@dataclass
class Item:
    name: str
    uom: str = "pcs"  # canonical unit: pcs | carton | kg | dozen | litre | bag | box | pack
    sale_price: float | None = None
    cost_price: float | None = None
    units_per_carton: int | None = None
    aliases: list[str] = field(default_factory=list)
    provenance: list[Provenance] = field(default_factory=list)
    id: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            self.id = "I-" + _short_hash(self.name.lower())


@dataclass
class StockLevel:
    item_id: str
    qty: float
    uom: str
    provenance: list[Provenance] = field(default_factory=list)


@dataclass
class DocLine:
    item_id: str
    qty: float
    uom: str
    rate: float
    amount: float = 0.0

    def __post_init__(self) -> None:
        if not self.amount:
            self.amount = round(self.qty * self.rate, 2)


@dataclass
class SalesDoc:
    party_id: str
    date: str  # ISO yyyy-mm-dd
    lines: list[DocLine]
    paid: float = 0.0
    provenance: list[Provenance] = field(default_factory=list)
    id: str = ""
    ref: str = ""  # invoice / parchi number as written in the source, if any
    flags: list[str] = field(default_factory=list)  # e.g. "only_in_whatsapp", "mismatch"

    @property
    def total(self) -> float:
        return round(sum(l.amount for l in self.lines), 2)

    @property
    def outstanding(self) -> float:
        return round(self.total - self.paid, 2)

    def __post_init__(self) -> None:
        if not self.id:
            self.id = "S-" + _short_hash(json.dumps([self.party_id, self.date, [asdict(l) for l in self.lines]] + ([self.ref] if self.ref else [])))


@dataclass
class PurchaseDoc:
    party_id: str
    date: str
    lines: list[DocLine]
    paid: float = 0.0
    provenance: list[Provenance] = field(default_factory=list)
    id: str = ""
    ref: str = ""
    flags: list[str] = field(default_factory=list)

    @property
    def total(self) -> float:
        return round(sum(l.amount for l in self.lines), 2)

    def __post_init__(self) -> None:
        if not self.id:
            self.id = "B-" + _short_hash(json.dumps([self.party_id, self.date, [asdict(l) for l in self.lines]] + ([self.ref] if self.ref else [])))


@dataclass
class Payment:
    party_id: str
    date: str
    amount: float
    direction: Literal["in", "out"] = "in"  # in = customer paid us
    provenance: list[Provenance] = field(default_factory=list)
    id: str = ""
    flags: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.id:
            self.id = "M-" + _short_hash(f"{self.party_id}|{self.date}|{self.amount}|{self.direction}")


@dataclass
class OpeningBalance:
    """Receivable (udhaar) carried over from the khata at migration time."""
    party_id: str
    amount: float
    date: str
    provenance: list[Provenance] = field(default_factory=list)


@dataclass
class CleaningAction:
    """One line of the migration X-ray: what was cleaned and why."""
    kind: str  # merge_party | merge_item | number | unit | missing | date | phone | skip
    before: str
    after: str
    reason: str
    provenance: list[Provenance] = field(default_factory=list)


@dataclass
class Promise:
    """A customer's payment promise found in chat ("Friday ko de dunga")."""
    party_id: str
    said_on: str  # date the promise was made
    due: str  # date promised
    amount: float | None = None
    provenance: list[Provenance] = field(default_factory=list)


@dataclass
class Dataset:
    parties: dict[str, Party] = field(default_factory=dict)
    items: dict[str, Item] = field(default_factory=dict)
    stock: list[StockLevel] = field(default_factory=list)
    sales: list[SalesDoc] = field(default_factory=list)
    purchases: list[PurchaseDoc] = field(default_factory=list)
    payments: list[Payment] = field(default_factory=list)
    openings: list[OpeningBalance] = field(default_factory=list)
    xray: list[CleaningAction] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    promises: list[Promise] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)  # reconciliation: leakage / mismatch, with proofs
    stats: dict[str, Any] = field(default_factory=dict)  # ingest stats (messages read by rules vs AI, ...)

    def to_dict(self) -> dict[str, Any]:
        return {
            "parties": [asdict(p) for p in self.parties.values()],
            "items": [asdict(i) for i in self.items.values()],
            "stock": [asdict(s) for s in self.stock],
            "sales": [asdict(s) | {"total": s.total} for s in self.sales],
            "purchases": [asdict(p) | {"total": p.total} for p in self.purchases],
            "payments": [asdict(p) for p in self.payments],
            "openings": [asdict(o) for o in self.openings],
            "xray": [asdict(x) for x in self.xray],
            "warnings": self.warnings,
            "promises": [asdict(p) for p in self.promises],
            "findings": self.findings,
            "stats": self.stats,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Dataset":
        def prov(lst: list[dict]) -> list[Provenance]:
            return [Provenance(**p) for p in lst or []]

        ds = cls()
        for p in d.get("parties", []):
            p = dict(p); p["provenance"] = prov(p.get("provenance"))
            ds.parties[p["id"]] = Party(**p)
        for i in d.get("items", []):
            i = dict(i); i["provenance"] = prov(i.get("provenance"))
            ds.items[i["id"]] = Item(**i)
        for s in d.get("stock", []):
            s = dict(s); s["provenance"] = prov(s.get("provenance"))
            ds.stock.append(StockLevel(**s))
        for key, klass in (("sales", SalesDoc), ("purchases", PurchaseDoc)):
            for s in d.get(key, []):
                s = {k: v for k, v in s.items() if k != "total"}
                s["provenance"] = prov(s.get("provenance"))
                s["lines"] = [DocLine(**l) for l in s["lines"]]
                getattr(ds, key).append(klass(**s))
        for p in d.get("payments", []):
            p = dict(p); p["provenance"] = prov(p.get("provenance"))
            ds.payments.append(Payment(**p))
        for o in d.get("openings", []):
            o = dict(o); o["provenance"] = prov(o.get("provenance"))
            ds.openings.append(OpeningBalance(**o))
        for x in d.get("xray", []):
            x = dict(x); x["provenance"] = prov(x.get("provenance"))
            ds.xray.append(CleaningAction(**x))
        ds.warnings = list(d.get("warnings", []))
        for p in d.get("promises", []):
            p = dict(p); p["provenance"] = prov(p.get("provenance"))
            ds.promises.append(Promise(**p))
        ds.findings = list(d.get("findings", []))
        ds.stats = dict(d.get("stats", {}))
        return ds


def _short_hash(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:10]
