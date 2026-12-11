"""Sage Business Cloud Accounting adapter (Accounting API v3.1). Tier: connector.
Built from Sage's developer docs; NOT yet run against a live Sage business (needs a developer account,
trial business in UK/IE/CA). OAuth2 authorization code -> refresh token (rotates; written back)."""
from __future__ import annotations

from ..canonical import Item, Party, Payment, PurchaseDoc, SalesDoc
from . import http
from .base import ERPAdapter, ErpRef, SkillPack
from .common import OAuth2, note

SKILL = SkillPack(
    erp="sage", display_name="Sage Accounting", tier="connector",
    api="REST https://api.accounting.sage.com/v3.1", auth="OAuth2: client_id, client_secret, refresh_token (rotates)",
    mapping={"Party": "contacts (contact_type_ids CUSTOMER / SUPPLIER)", "Item": "products (item_code = canonical id)",
             "SalesDoc": "sales_invoices", "PurchaseDoc": "purchase_invoices",
             "Payment": "contact_payments (CUSTOMER_RECEIPT / VENDOR_PAYMENT, allocated to invoices)"},
    required_fields={"sales_invoices": ["contact_id", "date", "invoice_lines[].ledger_account_id", "quantity", "unit_price"]},
    quirks=["Every invoice line needs a ledger account (Zariya looks up the default sales/purchase ledger)",
            "Trial businesses exist only for UK, Ireland and Canada", "Refresh tokens rotate on every refresh",
            "contacts.balance gives the outstanding amount per customer"],
    docs=["https://developer.sage.com/accounting/reference/", "https://developer.sage.com/accounting/guides/getting-started/developer_signup"],
    status_note="Built from Sage's API docs; not yet run against a live Sage business (needs your developer account).")

BASE = "https://api.accounting.sage.com/v3.1"


class SageAdapter(ERPAdapter):
    key, skill = "sage", SKILL

    def __init__(self, creds: dict, persist=None):
        super().__init__(creds)
        self.oauth = OAuth2("https://oauth.accounting.sage.com/token", creds, basic=False, persist=persist)
        self._ledgers: dict[str, str] = {}
        self._bank: str | None = None
        self._tax: str | None = None

    def call(self, method, path, params=None, body=None):
        return http.request(method, BASE + path, headers={"Authorization": f"Bearer {self.oauth.token()}"}, params=params, json_body=body)

    def _ref(self, model, id_, label):
        return ErpRef(self.key, model, str(id_), f"https://accounting.sage.com/{model}/{id_}", label)

    def health(self):
        b = self.call("GET", "/business")
        return {"ok": True, "business": b.get("name")}

    def ledger(self, kind: str) -> str:
        if kind not in self._ledgers:
            cls = {"sales": "SALES", "purchase": "DIRECT_EXPENSES"}[kind]
            rows = self.call("GET", "/ledger_accounts", {"ledger_account_type_id": cls, "items_per_page": 1}).get("$items", [])
            if not rows:
                raise RuntimeError(f"Sage: no {cls} ledger account")
            self._ledgers[kind] = rows[0]["id"]
        return self._ledgers[kind]

    def tax(self) -> str:
        if self._tax is None:
            rows = self.call("GET", "/tax_rates", {"items_per_page": 50, "attributes": "percentage"}).get("$items", [])
            zero = next((r for r in rows if float(r.get("percentage") or 0) == 0), rows[0] if rows else {"id": ""})
            self._tax = zero["id"]
        return self._tax

    def bank(self) -> str:
        if self._bank is None:
            rows = self.call("GET", "/bank_accounts", {"items_per_page": 1}).get("$items", [])
            if not rows:
                raise RuntimeError("Sage: no bank account")
            self._bank = rows[0]["id"]
        return self._bank

    def upsert_party(self, p: Party) -> ErpRef:
        found = self.call("GET", "/contacts", {"search": p.name, "items_per_page": 5}).get("$items", [])
        hit = next((c for c in found if c.get("displayed_as", "").split(" (")[0].strip().lower() == p.name.lower()), None)
        if hit:
            return self._ref("contacts", hit["id"], p.name)
        types = (["CUSTOMER"] if "customer" in p.roles else []) + (["VENDOR"] if "supplier" in p.roles else [])
        c = self.call("POST", "/contacts", body={"contact": {"name": p.name, "contact_type_ids": types or ["CUSTOMER"], "reference": p.id[:25],
                                                              "notes": note(p.provenance, p.id, p.aliases)[:500]}})
        return self._ref("contacts", c["id"], p.name)

    def upsert_item(self, i: Item) -> ErpRef:
        found = self.call("GET", "/products", {"search": i.id, "items_per_page": 1}).get("$items", [])
        if found:
            return self._ref("products", found[0]["id"], i.name)
        r = self.call("POST", "/products", body={"product": {"description": i.name[:200], "item_code": i.id,
                                                             "sales_prices": [{"price_name": "Selling Price", "price": i.sale_price or 0}],
                                                             "cost_price": i.cost_price or 0}})
        return self._ref("products", r["id"], i.name)

    def _lines(self, d, items, kind):
        return [{"description": items[l.item_id].label or "item", "product_id": items[l.item_id].id, "quantity": l.qty, "unit_price": l.rate,
                 "ledger_account_id": self.ledger(kind), "tax_rate_id": self.tax()} for l in d.lines]

    def create_sale(self, d: SalesDoc, party, items, live=False) -> ErpRef:
        found = self.call("GET", "/sales_invoices", {"search": d.id, "items_per_page": 1}).get("$items", [])
        if found:
            return self._ref("sales_invoices", found[0]["id"], f"Invoice {d.total:g}")
        inv = self.call("POST", "/sales_invoices", body={"sales_invoice": {"contact_id": party.id, "date": d.date, "reference": d.id[:25],
                                                                          "notes": note(d.provenance, d.id)[:500], "invoice_lines": self._lines(d, items, "sales")}})
        if d.paid:
            self._receipt(party.id, d.date, d.paid, [{"artefact_id": inv["id"], "amount": min(d.paid, d.total)}], f"{d.id}-PAY")
        return self._ref("sales_invoices", inv["id"], f"Invoice {d.total:g}")

    def create_purchase(self, d: PurchaseDoc, party, items) -> ErpRef:
        inv = self.call("POST", "/purchase_invoices", body={"purchase_invoice": {"contact_id": party.id, "date": d.date, "vendor_reference": d.id[:25],
                                                                                "invoice_lines": self._lines(d, items, "purchase")}})
        return self._ref("purchase_invoices", inv["id"], f"Bill {d.total:g}")

    def _receipt(self, contact: str, date: str, amount: float, alloc: list[dict], ref: str, incoming: bool = True):
        return self.call("POST", "/contact_payments", body={"contact_payment": {
            "transaction_type_id": "CUSTOMER_RECEIPT" if incoming else "VENDOR_PAYMENT", "contact_id": contact, "bank_account_id": self.bank(),
            "date": date, "total_amount": round(amount, 2), "reference": ref[:25], "allocated_artefacts": alloc}})

    def record_payment(self, p: Payment, party) -> ErpRef:
        r = self._receipt(party.id, p.date, p.amount, [], p.id, p.direction == "in")
        return self._ref("contact_payments", r["id"], f"Payment {p.amount:g}")

    def receivables(self):
        rows = self.call("GET", "/contacts", {"contact_type_id": "CUSTOMER", "attributes": "balance", "items_per_page": 200}).get("$items", [])
        return sorted([{"party": r["displayed_as"].split(" (")[0], "amount": round(float(r.get("balance") or 0), 2), "ref_url": ""}
                       for r in rows if float(r.get("balance") or 0) > 0.005], key=lambda x: -x["amount"])
