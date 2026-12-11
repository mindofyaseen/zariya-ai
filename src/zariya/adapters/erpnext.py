"""ERPNext v15/v16 (Frappe) adapter via REST (/api/resource, /api/method). Tier: deep, live-tested.

Mapping: Party -> Customer / Supplier, Item -> Item (stock item, UOM ensured), SalesDoc ->
Sales Invoice (submitted; po_no = canonical id; live mode update_stock=1), PurchaseDoc ->
Purchase Invoice (bill_no = canonical id), Payment -> Payment Entry (reference_no = canonical
id), StockLevel -> Stock Reconciliation, OpeningBalance -> Journal Entry (is_opening=Yes)."""
from __future__ import annotations

import json
import urllib.parse
from typing import Any

from ..canonical import Item, OpeningBalance, Party, Payment, PurchaseDoc, SalesDoc, StockLevel
from . import http
from .base import ERPAdapter, ErpRef, SkillPack

SKILL = SkillPack(
    erp="erpnext", display_name="ERPNext v16 (Frappe)", tier="deep",
    api="Frappe REST: /api/resource/<DocType>, /api/method/<dotted.path>",
    auth="API key + secret ('Authorization: token key:secret') in Secrets Manager",
    mapping={"Party": "Customer / Supplier", "Item": "Item (is_stock_item=1)", "SalesDoc": "Sales Invoice (docstatus=1)",
             "PurchaseDoc": "Purchase Invoice (docstatus=1)", "Payment": "Payment Entry", "StockLevel": "Stock Reconciliation",
             "OpeningBalance": "Journal Entry (is_opening=Yes, party=Customer)"},
    required_fields={"Customer": ["customer_name", "customer_group", "territory"], "Item": ["item_code", "item_group", "stock_uom"],
                     "Sales Invoice": ["customer", "posting_date", "items[].item_code", "items[].qty", "items[].rate"],
                     "Payment Entry": ["payment_type", "party_type", "party", "paid_from", "paid_to", "paid_amount"]},
    quirks=["Setup wizard must be completed (company, PKR, fiscal year) before any transaction",
            "Posting dates need set_posting_time=1, and must fall inside an existing Fiscal Year",
            "Customer document name = customer_name; duplicates get suffixes, so we look up by name first",
            "Opening udhaar uses a Journal Entry against 'Temporary Opening' instead of a fake invoice",
            "Submitting is docstatus=1 in the same insert call"],
    docs=["https://docs.frappe.io/framework/user/en/api/rest", "https://docs.erpnext.com/docs/user/manual/en"],
)

UOMS = {"pcs": "Nos", "kg": "Kg", "dozen": "Dozen", "litre": "Litre", "carton": "Carton", "bag": "Bag", "box": "Box"}


class ERPNextAdapter(ERPAdapter):
    key = "erpnext"
    skill = SKILL

    def __init__(self, creds: dict[str, Any]):
        super().__init__(creds)
        self.url = creds["url"].rstrip("/")
        self.h = {"Authorization": f"token {creds['api_key']}:{creds['api_secret']}"}
        self._company: dict | None = None
        self._uoms: set[str] = set()

    # ---------------------------------------------------------------- helpers
    def get(self, path: str, params: dict | None = None) -> Any:
        return http.request("GET", f"{self.url}{path}", headers=self.h, params=params)

    def post(self, path: str, body: dict) -> Any:
        return http.request("POST", f"{self.url}{path}", headers=self.h, json_body=body)

    def find(self, doctype: str, filters: list, fields: list[str] | None = None, limit: int = 500) -> list[dict]:
        """limit=0 pages through everything (reads over 500 customers must not silently stop at 500 rows)."""
        page = 500 if limit == 0 else min(limit, 500)
        out: list[dict] = []
        while True:
            r = self.get(f"/api/resource/{urllib.parse.quote(doctype)}",
                         {"filters": json.dumps(filters), "fields": json.dumps(fields or ["name"]),
                          "limit_start": len(out), "limit_page_length": page})
            rows = r.get("data", [])
            out += rows
            if limit or len(rows) < page:
                return out[:limit] if limit else out

    def insert(self, doctype: str, doc: dict) -> dict:
        return self.post(f"/api/resource/{urllib.parse.quote(doctype)}", doc)["data"]

    def link(self, doctype: str, name: str) -> str:
        slug = doctype.lower().replace(" ", "-")
        return f"{self.url}/app/{slug}/{urllib.parse.quote(name)}"

    def _ref(self, doctype: str, name: str, label: str) -> ErpRef:
        return ErpRef("erpnext", doctype, name, self.link(doctype, name), label)

    @property
    def company(self) -> dict:
        if self._company is None:
            comps = self.find("Company", [], ["name", "abbr", "default_receivable_account", "default_payable_account",
                                              "default_cash_account", "default_currency"])
            if not comps:
                raise RuntimeError("ERPNext setup wizard not completed (no Company)")
            self._company = comps[0]
        return self._company

    def account(self, kind: str) -> str:
        c = self.company
        if kind == "temp_opening":
            return f"Temporary Opening - {c['abbr']}"
        return c[{"receivable": "default_receivable_account", "payable": "default_payable_account",
                  "cash": "default_cash_account"}[kind]]

    def leaf(self, doctype: str, prefer: str) -> str:
        """First non-group node (Customer Group / Territory / Supplier Group): ERPNext rejects group nodes."""
        key = f"_leaf_{doctype}"
        if not hasattr(self, key):
            rows = self.find(doctype, [["is_group", "=", 0]])
            names = [r["name"] for r in rows]
            setattr(self, key, prefer if prefer in names else (names[0] if names else prefer))
        return getattr(self, key)

    def warehouse(self) -> str:
        return f"Stores - {self.company['abbr']}"

    def uom(self, canon: str) -> str:
        name = UOMS.get(canon, "Nos")
        if name not in self._uoms:
            if not self.find("UOM", [["name", "=", name]]):
                try:
                    self.insert("UOM", {"uom_name": name, "must_be_whole_number": 0})
                except http.HttpError as e:  # another writer thread created it first
                    if "DuplicateEntryError" not in str(e) and "409" not in str(e):
                        raise
            self._uoms.add(name)
        return name

    # ---------------------------------------------------------------- lifecycle
    def health(self) -> dict:
        v = self.get("/api/method/frappe.auth.get_logged_user")
        return {"ok": True, "user": v.get("message"), "company": self.company["name"], "url": self.url}

    # ---------------------------------------------------------------- writes
    def upsert_party(self, p: Party) -> ErpRef:
        doctype = "Supplier" if p.roles == ["supplier"] else "Customer"
        name_field = "supplier_name" if doctype == "Supplier" else "customer_name"
        existing = self.find(doctype, [[name_field, "=", p.name]])
        note = _note(p.provenance, p.aliases, p.id) + (f" Phone: {p.phone}." if p.phone else "")
        if existing:
            return self._ref(doctype, existing[0]["name"], p.name)
        if doctype == "Customer":
            doc = self.insert("Customer", {"customer_name": p.name, "customer_type": "Company", "customer_group": self.leaf("Customer Group", "Commercial"),
                                           "territory": self.leaf("Territory", "Pakistan"), "customer_details": note})
        else:
            doc = self.insert("Supplier", {"supplier_name": p.name, "supplier_group": self.leaf("Supplier Group", "Distributor"), "supplier_details": note})
        if "supplier" in p.roles and "customer" in p.roles and doctype == "Customer":
            if not self.find("Supplier", [["supplier_name", "=", p.name]]):
                self.insert("Supplier", {"supplier_name": p.name, "supplier_group": self.leaf("Supplier Group", "Distributor"), "supplier_details": note})
        return self._ref(doctype, doc["name"], p.name)

    def _supplier(self, party: ErpRef) -> str:
        if party.model == "Supplier":
            return party.id
        found = self.find("Supplier", [["supplier_name", "=", party.label]])
        if found:
            return found[0]["name"]
        return self.insert("Supplier", {"supplier_name": party.label, "supplier_group": self.leaf("Supplier Group", "Distributor")})["name"]

    def upsert_item(self, i: Item) -> ErpRef:
        code = i.name[:140]
        existing = self.find("Item", [["item_code", "=", code]])
        if existing:
            return self._ref("Item", existing[0]["name"], i.name)
        doc = self.insert("Item", {"item_code": code, "item_name": i.name, "item_group": "All Item Groups", "stock_uom": self.uom(i.uom),
                                   "is_stock_item": 1, "standard_rate": i.sale_price or 0, "valuation_rate": i.cost_price or i.sale_price or 1,
                                   "description": _note(i.provenance, i.aliases, i.id)})
        return self._ref("Item", doc["name"], i.name)

    def _items(self, lines, items: dict[str, ErpRef], with_wh: bool = False) -> list[dict]:
        out = []
        for l in lines:
            row = {"item_code": items[l.item_id].id, "qty": l.qty, "rate": l.rate, "uom": self.uom(l.uom), "conversion_factor": 1}
            if with_wh:
                row["warehouse"] = self.warehouse()
            out.append(row)
        return out

    def create_sale(self, d: SalesDoc, party: ErpRef, items: dict[str, ErpRef], live: bool = False) -> ErpRef:
        existing = self.find("Sales Invoice", [["po_no", "=", d.id], ["docstatus", "=", 1]])
        if existing:
            return self._ref("Sales Invoice", existing[0]["name"], f"Sales Invoice {d.total:g}")
        doc = self.insert("Sales Invoice", {
            "customer": party.id, "posting_date": d.date, "set_posting_time": 1, "due_date": d.date, "po_no": d.id,
            "update_stock": 1 if live else 0, "set_warehouse": self.warehouse() if live else None,
            "remarks": _note(d.provenance, None, d.id), "items": self._items(d.lines, items, with_wh=live), "docstatus": 1})
        if d.paid:
            self._receive_against(doc["name"], d.paid, d.date, d.id)
        return self._ref("Sales Invoice", doc["name"], f"Sales Invoice {d.total:g}")

    def _receive_against(self, invoice: str, amount: float, date: str, ref: str) -> None:
        pe = self.post("/api/method/erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry",
                       {"dt": "Sales Invoice", "dn": invoice})["message"]
        pe.update({"paid_amount": amount, "received_amount": amount, "posting_date": date, "reference_no": f"{ref}-PAY",
                   "reference_date": date, "docstatus": 1})
        for r in pe.get("references", []):
            r["allocated_amount"] = min(amount, r.get("outstanding_amount", amount))
        self.insert("Payment Entry", pe)

    def create_purchase(self, d: PurchaseDoc, party: ErpRef, items: dict[str, ErpRef]) -> ErpRef:
        existing = self.find("Purchase Invoice", [["bill_no", "=", d.id], ["docstatus", "=", 1]])
        if existing:
            return self._ref("Purchase Invoice", existing[0]["name"], f"Purchase Invoice {d.total:g}")
        doc = self.insert("Purchase Invoice", {
            "supplier": self._supplier(party), "posting_date": d.date, "set_posting_time": 1, "bill_no": d.id, "bill_date": d.date,
            "due_date": d.date, "remarks": _note(d.provenance, None, d.id), "items": self._items(d.lines, items), "docstatus": 1})
        return self._ref("Purchase Invoice", doc["name"], f"Purchase Invoice {d.total:g}")

    def record_payment(self, p: Payment, party: ErpRef) -> ErpRef:
        existing = self.find("Payment Entry", [["reference_no", "=", p.id], ["docstatus", "=", 1]])
        if existing:
            return self._ref("Payment Entry", existing[0]["name"], f"Payment {p.amount:g}")
        inbound = p.direction == "in"
        party_name = party.id if inbound else self._supplier(party)
        doc = self.insert("Payment Entry", {
            "payment_type": "Receive" if inbound else "Pay", "party_type": "Customer" if inbound else "Supplier", "party": party_name,
            "posting_date": p.date, "paid_amount": p.amount, "received_amount": p.amount, "mode_of_payment": "Cash",
            "paid_from": self.account("receivable") if inbound else self.account("cash"),
            "paid_to": self.account("cash") if inbound else self.account("payable"),
            "reference_no": p.id, "reference_date": p.date, "remarks": _note(p.provenance, None, p.id), "docstatus": 1})
        return self._ref("Payment Entry", doc["name"], f"Payment {p.amount:g}")

    def set_stock(self, s: StockLevel, item: ErpRef) -> ErpRef:
        bins = self.find("Bin", [["item_code", "=", item.id], ["warehouse", "=", self.warehouse()]], ["actual_qty"])
        if (bins and abs(bins[0]["actual_qty"] - s.qty) < 1e-6) or (not bins and s.qty == 0):
            return self._ref("Item", item.id, f"Stock already {s.qty:g}")
        doc = self.insert("Stock Reconciliation", {
            "purpose": "Stock Reconciliation" if bins else "Opening Stock", "posting_date": "2026-11-01", "set_posting_time": 1,
            "expense_account": self.account("temp_opening"),
            "items": [{"item_code": item.id, "warehouse": self.warehouse(), "qty": s.qty}], "docstatus": 1})
        return self._ref("Stock Reconciliation", doc["name"], f"Stock {s.qty:g}")

    def set_opening(self, o: OpeningBalance, party: ErpRef) -> ErpRef:
        ref = f"OPEN-{o.party_id}"
        existing = self.find("Journal Entry", [["cheque_no", "=", ref], ["docstatus", "=", 1]])
        if existing:
            return self._ref("Journal Entry", existing[0]["name"], f"Opening {o.amount:g}")
        doc = self.insert("Journal Entry", {
            "voucher_type": "Opening Entry", "is_opening": "Yes", "posting_date": "2026-10-31", "cheque_no": ref, "cheque_date": "2026-10-31",
            "user_remark": "Opening balance (khata) migrated by Zariya AI. " + _note(o.provenance, None, o.party_id),
            "accounts": [
                {"account": self.account("receivable"), "party_type": "Customer", "party": party.id, "debit_in_account_currency": o.amount},
                {"account": self.account("temp_opening"), "credit_in_account_currency": o.amount}],
            "docstatus": 1})
        return self._ref("Journal Entry", doc["name"], f"Opening {o.amount:g}")

    # ---------------------------------------------------------------- reads
    def receivables(self) -> list[dict]:
        rows = self.find("GL Entry", [["party_type", "=", "Customer"], ["is_cancelled", "=", 0]], ["party", "debit", "credit"], limit=0)
        bal: dict[str, float] = {}
        for r in rows:
            bal[r["party"]] = bal.get(r["party"], 0) + (r["debit"] or 0) - (r["credit"] or 0)
        return sorted([{"party": k, "amount": round(v, 2), "ref_url": self.link("Customer", k)} for k, v in bal.items()],
                      key=lambda x: -x["amount"])

    def sales_lines(self) -> list[dict]:
        try:  # one paged query with the child table joined (Frappe get_list supports `tabChild`.field)
            rows = self.find("Sales Invoice", [["docstatus", "=", 1]],
                             ["name", "customer", "posting_date", "`tabSales Invoice Item`.item_name",
                              "`tabSales Invoice Item`.qty", "`tabSales Invoice Item`.amount"], limit=0)
            if rows and "item_name" in rows[0]:
                return [{"date": r["posting_date"], "party": r["customer"], "item": r["item_name"], "qty": r["qty"],
                         "amount": r["amount"], "doc": r["name"], "ref_url": self.link("Sales Invoice", r["name"])} for r in rows]
        except http.HttpError:
            pass
        invs = {i["name"]: i for i in self.find("Sales Invoice", [["docstatus", "=", 1]], ["name", "customer", "posting_date"])}
        out = []
        for name, inv in invs.items():
            doc = self.get(f"/api/resource/Sales Invoice/{urllib.parse.quote(name)}")["data"]
            for it in doc.get("items", []):
                out.append({"date": inv["posting_date"], "party": inv["customer"], "item": it["item_name"], "qty": it["qty"],
                            "amount": it["amount"], "doc": name, "ref_url": self.link("Sales Invoice", name)})
        return out

    def parties(self) -> list[dict]:
        cust = self.find("Customer", [["disabled", "=", 0]], ["name", "customer_name", "customer_details"], limit=0)
        sup = {s["supplier_name"] for s in self.find("Supplier", [["disabled", "=", 0]], ["supplier_name"], limit=0)}
        out = [{"name": c["customer_name"], "ref": _cid(c.get("customer_details")), "phone": "", "city": "",
                "roles": ["customer"] + (["supplier"] if c["customer_name"] in sup else [])} for c in cust]
        names = {c["customer_name"] for c in cust}
        out += [{"name": s, "ref": "", "phone": "", "city": "", "roles": ["supplier"]} for s in sorted(sup - names)]
        return out

    def items(self) -> list[dict]:
        rows = self.find("Item", [["disabled", "=", 0]], ["item_code", "item_name", "stock_uom", "standard_rate", "valuation_rate", "description"], limit=0)
        return [{"name": r["item_name"] or r["item_code"], "ref": _cid(r.get("description")) or r["item_code"], "uom": r["stock_uom"],
                 "sale_price": r.get("standard_rate") or 0, "cost_price": r.get("valuation_rate") or 0} for r in rows]

    def stock_levels(self) -> list[dict]:
        bins = self.find("Bin", [], ["item_code", "actual_qty", "stock_uom"], limit=0)
        return [{"item": b["item_code"], "qty": b["actual_qty"], "uom": b["stock_uom"], "ref_url": self.link("Item", b["item_code"])} for b in bins]


def _cid(note: str | None) -> str:
    """The canonical id Zariya wrote into the record's notes ("Created by Zariya AI [P-...]")."""
    import re
    m = re.search(r"\[((?:P|I)-[0-9a-f]{10})\]", note or "")
    return m.group(1) if m else ""


def _note(prov, aliases, cid) -> str:
    cites = "; ".join(f"{p.file} · {p.location}" for p in (prov or [])[:5])
    al = f" Also written as: {', '.join(aliases[:6])}." if aliases else ""
    return f"Created by Zariya AI [{cid}]. Source: {cites}.{al}"
