"""Odoo 17/18 Community adapter (XML-RPC external API). Tier: deep, live-tested.

Mapping: Party -> res.partner, Item -> product.product (storable), SalesDoc -> account.move
(out_invoice; live mode also sale.order confirmed + delivered), PurchaseDoc -> account.move
(in_invoice), Payment -> account.payment, StockLevel -> stock.quant inventory adjustment,
OpeningBalance -> out_invoice line "Opening balance (khata)". Every record stores the
canonical id (ref/default_code/invoice ref) so migrations are idempotent, and a provenance
note so the owner can see where it came from.
"""
from __future__ import annotations

import http.client
import xmlrpc.client
from typing import Any

from ..canonical import Item, OpeningBalance, Party, Payment, PurchaseDoc, SalesDoc, StockLevel
from .base import ERPAdapter, ErpRef, SkillPack

SKILL = SkillPack(
    erp="odoo", display_name="Odoo 18 Community", tier="deep",
    api="XML-RPC external API (/xmlrpc/2/common, /xmlrpc/2/object)",
    auth="database + login + password/API key (Secrets Manager)",
    mapping={"Party": "res.partner (customer_rank/supplier_rank)", "Item": "product.product (is_storable)",
             "SalesDoc": "account.move out_invoice (+ sale.order in live mode)", "PurchaseDoc": "account.move in_invoice",
             "Payment": "account.payment", "StockLevel": "stock.quant (inventory adjustment)",
             "OpeningBalance": "account.move out_invoice 'Opening balance (khata)'"},
    required_fields={"res.partner": ["name"], "product.product": ["name", "type"],
                     "account.move": ["move_type", "partner_id", "invoice_line_ids"], "account.payment": ["amount", "partner_id", "payment_type"]},
    quirks=["Odoo 18 uses type='consu' + is_storable=True for stocked products",
            "account.payment reference field is 'memo' in 18 ('ref' in 17) - detected at runtime",
            "Units of measure must be in the same category; Carton/Bag/Box are created as bigger units of 'Unit'",
            "Invoices must be posted (action_post) to affect receivables",
            "Partner 'credit' field = total receivable, used by the Ask agent"],
    docs=["https://www.odoo.com/documentation/18.0/developer/reference/external_api.html"],
)

UOM_NAMES = {"pcs": "Units", "kg": "kg", "dozen": "Dozens", "litre": "L"}
BIG_UOMS = {"carton": "Carton", "bag": "Bag", "box": "Box"}


class _Transport(xmlrpc.client.SafeTransport):
    def make_connection(self, host):  # 60s timeout
        conn = super().make_connection(host)
        if isinstance(conn, http.client.HTTPSConnection):
            conn.timeout = 60
        return conn


class OdooAdapter(ERPAdapter):
    key = "odoo"
    skill = SKILL

    def __init__(self, creds: dict[str, Any]):
        super().__init__(creds)
        self.url = creds["url"].rstrip("/")
        self.db, self.login, self.pw = creds["db"], creds["login"], creds["password"]
        self._common = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/common", transport=_Transport(), allow_none=True)
        self._obj = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/object", transport=_Transport(), allow_none=True)
        self._uid: int | None = None
        self._uom_cache: dict[str, int] = {}
        self._fields_cache: dict[str, set[str]] = {}

    # ---------------------------------------------------------------- helpers
    @property
    def uid(self) -> int:
        if self._uid is None:
            self._uid = self._common.authenticate(self.db, self.login, self.pw, {})
            if not self._uid:
                raise RuntimeError("Odoo authentication failed")
        return self._uid

    def call(self, model: str, method: str, args: list, kw: dict | None = None) -> Any:
        return self._obj.execute_kw(self.db, self.uid, self.pw, model, method, args, kw or {})

    def call_void(self, model: str, method: str, args: list, kw: dict | None = None) -> None:
        """For methods that return None (Odoo cannot marshal None over XML-RPC; the call itself succeeded)."""
        try:
            self.call(model, method, args, kw)
        except xmlrpc.client.Fault as e:
            if "cannot marshal None" not in str(e.faultString):
                raise

    def search_one(self, model: str, domain: list) -> int | None:
        ids = self.call(model, "search", [domain], {"limit": 1})
        return ids[0] if ids else None

    def fields(self, model: str) -> set[str]:
        if model not in self._fields_cache:
            self._fields_cache[model] = set(self.call(model, "fields_get", [], {"attributes": ["type"]}).keys())
        return self._fields_cache[model]

    def link(self, model: str, rid: int) -> str:
        # one Odoo server can hold one database per business: the link must open THIS business's database
        q = f"?db={self.db}"
        return f"{self.url}/odoo/{model}/{rid}{q}" if model else f"{self.url}/web/login{q}"

    def _ref(self, model: str, rid: int, label: str) -> ErpRef:
        return ErpRef("odoo", model, str(rid), self.link(model, rid), label)

    def line_uom(self, product_id: int, uom: str) -> int:
        """UoM for a document line: the written unit if Odoo can convert it to the product's unit, else the product's unit."""
        want = self.uom_id(uom)
        key = f"p{product_id}"
        if key not in self._uom_cache:
            self._uom_cache[key] = self.call("product.product", "read", [[product_id]], {"fields": ["uom_id"]})[0]["uom_id"][0]
        prod = self._uom_cache[key]
        if want == prod:
            return want
        cats = {r["id"]: r["category_id"][0] for r in self.call("uom.uom", "read", [[want, prod]], {"fields": ["category_id"]})}
        return want if cats.get(want) == cats.get(prod) else prod

    def uom_id(self, uom: str, per_carton: int | None = None) -> int:
        if uom in self._uom_cache:
            return self._uom_cache[uom]
        name = UOM_NAMES.get(uom) or BIG_UOMS.get(uom) or "Units"
        rid = self.search_one("uom.uom", [["name", "=", name]])
        if not rid and uom in BIG_UOMS:
            unit_cat = self.call("uom.uom", "read", [[self.uom_id("pcs")]], {"fields": ["category_id"]})[0]["category_id"][0]
            rid = self.call("uom.uom", "create", [{"name": name, "category_id": unit_cat, "uom_type": "bigger",
                                                    "factor_inv": float(per_carton or 12), "rounding": 0.01}])
        if not rid:
            rid = self.search_one("uom.uom", [["name", "=", "Units"]])
        self._uom_cache[uom] = rid
        return rid

    # ---------------------------------------------------------------- lifecycle
    def health(self) -> dict:
        v = self._common.version()
        return {"ok": bool(self.uid), "version": v.get("server_version"), "url": self.url}

    def configure_company(self, name: str, currency: str = "PKR", country_code: str = "PK") -> None:
        cur = self.call("res.currency", "search", [[["name", "=", currency], ["active", "in", [True, False]]]])
        if cur:
            self.call_void("res.currency", "write", [cur, {"active": True}])
        country = self.search_one("res.country", [["code", "=", country_code]])
        vals: dict[str, Any] = {"name": name, "country_id": country}
        has_moves = self.call("account.move.line", "search_count", [[]])
        if cur and not has_moves:
            vals["currency_id"] = cur[0]
        self.call_void("res.company", "write", [[1], vals])

    # ---------------------------------------------------------------- writes
    def upsert_party(self, p: Party) -> ErpRef:
        vals = {"name": p.name, "ref": p.id, "phone": p.phone or False, "city": p.city or False,
                "comment": _note(p.provenance, aliases=p.aliases),
                "customer_rank": 1 if "customer" in p.roles else 0, "supplier_rank": 1 if "supplier" in p.roles else 0}
        rid = self.search_one("res.partner", [["ref", "=", p.id]])
        if rid:
            self.call("res.partner", "write", [[rid], vals])
        else:
            rid = self.call("res.partner", "create", [vals])
        return self._ref("res.partner", rid, p.name)

    def upsert_item(self, i: Item) -> ErpRef:
        uom = self.uom_id(i.uom, i.units_per_carton)
        vals: dict[str, Any] = {"name": i.name, "default_code": i.id, "list_price": i.sale_price or 0,
                                "standard_price": i.cost_price or 0, "uom_id": uom, "uom_po_id": uom,
                                "description": _note(i.provenance, aliases=i.aliases)}
        if "is_storable" in self.fields("product.product"):
            vals.update({"type": "consu", "is_storable": True})
        else:
            vals["type"] = "product"
        rid = self.search_one("product.product", [["default_code", "=", i.id]])
        if rid:
            vals.pop("uom_id"); vals.pop("uom_po_id")
            self.call("product.product", "write", [[rid], vals])
        else:
            rid = self.call("product.product", "create", [vals])
        return self._ref("product.product", rid, i.name)

    def _invoice(self, move_type: str, ref: str, partner: ErpRef, date: str, lines: list[dict], note: str) -> int:
        existing = self.search_one("account.move", [["ref", "=", ref], ["move_type", "=", move_type], ["state", "!=", "cancel"]])
        if existing:
            return existing
        mid = self.call("account.move", "create", [{
            "move_type": move_type, "partner_id": int(partner.id), "invoice_date": date, "date": date, "ref": ref,
            "narration": note, "invoice_line_ids": [(0, 0, l) for l in lines]}])
        self.call_void("account.move", "action_post", [[mid]])
        return mid

    def _lines(self, lines, items: dict[str, ErpRef]) -> list[dict]:
        out = []
        for l in lines:
            out.append({"product_id": int(items[l.item_id].id), "quantity": l.qty, "price_unit": l.rate,
                        "product_uom_id": self.line_uom(int(items[l.item_id].id), l.uom), "tax_ids": [(6, 0, [])]})
        return out

    def create_sale(self, d: SalesDoc, party: ErpRef, items: dict[str, ErpRef], live: bool = False) -> ErpRef:
        so_id = None
        if live:
            so_id = self._live_sale_order(d, party, items)
        mid = self._invoice("out_invoice", d.id, party, d.date, self._lines(d.lines, items), _note(d.provenance))
        if d.paid:
            mv = self.call("account.move", "read", [[mid]], {"fields": ["amount_residual", "name"]})[0]
            memo_field = "memo" if "memo" in self.fields("account.payment") else "ref"
            already = self.search_one("account.payment", [[memo_field, "=", mv["name"]], ["state", "not in", ["draft", "canceled", "cancel"]]])
            # idempotent: Odoo 18 keeps residual > 0 while a payment is "in process", so check payments too
            if not already and mv["amount_residual"] > 0.01:
                self._pay_invoice(mid, min(d.paid, mv["amount_residual"]), d.date)
        ref = self._ref("account.move", mid, f"Invoice {d.id} ({d.total:g})")
        if so_id:
            ref.label += f" + Sale Order #{so_id}"
        return ref

    def _live_sale_order(self, d: SalesDoc, party: ErpRef, items: dict[str, ErpRef]) -> int | None:
        """Live sync: confirmed sale order + validated delivery so stock moves too (best effort)."""
        try:
            so = self.call("sale.order", "create", [{"partner_id": int(party.id), "client_order_ref": d.id,
                                                      "note": _note(d.provenance), "order_line": [
                (0, 0, {"product_id": int(items[l.item_id].id), "product_uom_qty": l.qty, "price_unit": l.rate,
                        "product_uom": self.line_uom(int(items[l.item_id].id), l.uom), "tax_id": [(6, 0, [])]}) for l in d.lines]}])
            self.call_void("sale.order", "action_confirm", [[so]])
            picks = self.call("stock.picking", "search", [[["sale_id", "=", so], ["state", "not in", ["done", "cancel"]]]])
            for pk in picks:
                moves = self.call("stock.move", "search_read", [[["picking_id", "=", pk]]], {"fields": ["product_uom_qty"]})
                for mv in moves:
                    self.call("stock.move", "write", [[mv["id"]], {"quantity": mv["product_uom_qty"], "picked": True}])
                self.call_void("stock.picking", "button_validate", [[pk]], {"context": {"skip_backorder": True, "skip_sms": True}})
            return so
        except Exception:
            return None

    def _pay_invoice(self, move_id: int, amount: float, date: str) -> None:
        ctx = {"active_model": "account.move", "active_ids": [move_id]}
        wiz = self.call("account.payment.register", "create", [{"amount": amount, "payment_date": date}], {"context": ctx})
        self.call_void("account.payment.register", "action_create_payments", [[wiz]], {"context": ctx})

    def create_purchase(self, d: PurchaseDoc, party: ErpRef, items: dict[str, ErpRef]) -> ErpRef:
        mid = self._invoice("in_invoice", d.id, party, d.date, self._lines(d.lines, items), _note(d.provenance))
        return self._ref("account.move", mid, f"Vendor bill {d.id} ({d.total:g})")

    def record_payment(self, p: Payment, party: ErpRef) -> ErpRef:
        memo_field = "memo" if "memo" in self.fields("account.payment") else "ref"
        rid = self.search_one("account.payment", [[memo_field, "=", p.id]])
        if not rid:
            rid = self.call("account.payment", "create", [{
                "payment_type": "inbound" if p.direction == "in" else "outbound",
                "partner_type": "customer" if p.direction == "in" else "supplier",
                "partner_id": int(party.id), "amount": p.amount, "date": p.date, memo_field: p.id}])
            self.call_void("account.payment", "action_post", [[rid]])
        return self._ref("account.payment", rid, f"Payment {p.amount:g}")

    def set_stock(self, s: StockLevel, item: ErpRef) -> ErpRef:
        loc = self.search_one("stock.location", [["usage", "=", "internal"]])
        pid = int(item.id)
        prod_uom = self.call("product.product", "read", [[pid]], {"fields": ["uom_id"]})[0]["uom_id"][0]
        qty = s.qty
        if self.uom_id(s.uom) != prod_uom:  # convert via Odoo's own UoM factors
            f = {r["id"]: r["factor"] for r in self.call("uom.uom", "read", [[self.uom_id(s.uom), prod_uom]], {"fields": ["factor"]})}
            qty = s.qty / f[self.uom_id(s.uom)] * f[prod_uom]
        ctx = {"inventory_mode": True}
        qid = self.search_one("stock.quant", [["product_id", "=", pid], ["location_id", "=", loc]])
        if qid:
            self.call("stock.quant", "write", [[qid], {"inventory_quantity": qty}], {"context": ctx})
        else:
            qid = self.call("stock.quant", "create", [{"product_id": pid, "location_id": loc, "inventory_quantity": qty}], {"context": ctx})
        self.call_void("stock.quant", "action_apply_inventory", [[qid]], {"context": ctx})
        return self._ref("stock.quant", qid, f"Stock {qty:g}")

    def set_opening(self, o: OpeningBalance, party: ErpRef) -> ErpRef:
        ref = f"OPEN-{o.party_id}"
        mid = self._invoice("out_invoice", ref, party, o.date, [{"name": "Opening balance (khata) migrated by Zariya AI",
                                                                  "quantity": 1, "price_unit": o.amount, "tax_ids": [(6, 0, [])]}],
                            _note(o.provenance))
        return self._ref("account.move", mid, f"Opening balance {o.amount:g}")

    # ---------------------------------------------------------------- reads
    def receivables(self) -> list[dict]:
        rows = self.call("account.move", "read_group", [[["move_type", "=", "out_invoice"], ["state", "=", "posted"]],
                                                         ["amount_residual:sum"], ["partner_id"]], {"lazy": False})
        bal: dict[int, dict] = {}
        for r in rows:
            pid, name = r["partner_id"]
            bal[pid] = {"party": name, "amount": round(r["amount_residual"], 2), "ref_url": self.link("res.partner", pid)}
        # unallocated customer payments also reduce what they owe
        pays = self.call("account.payment", "search_read", [[["payment_type", "=", "inbound"], ["state", "not in", ["draft", "canceled", "cancel"]], ["is_reconciled", "=", False]]],
                         {"fields": ["partner_id", "amount"]})
        for p in pays:
            if p["partner_id"] and p["partner_id"][0] in bal:
                bal[p["partner_id"][0]]["amount"] = round(bal[p["partner_id"][0]]["amount"] - p["amount"], 2)
        return sorted(bal.values(), key=lambda x: -x["amount"])

    def sales_lines(self) -> list[dict]:
        lines = self.call("account.move.line", "search_read", [[["move_id.move_type", "=", "out_invoice"], ["move_id.state", "=", "posted"],
                                                                ["display_type", "=", "product"]]],
                          {"fields": ["date", "partner_id", "product_id", "name", "quantity", "price_subtotal", "move_id"]})
        return [{"date": l["date"], "party": (l["partner_id"] or [0, ""])[1], "item": (l["product_id"] or [0, l["name"]])[1],
                 "qty": l["quantity"], "amount": l["price_subtotal"], "doc": l["move_id"][1],
                 "ref_url": self.link("account.move", l["move_id"][0])} for l in lines]

    def parties(self) -> list[dict]:
        rows = self.call("res.partner", "search_read", [["|", ["customer_rank", ">", 0], ["supplier_rank", ">", 0]]],
                         {"fields": ["name", "ref", "phone", "city", "customer_rank", "supplier_rank"]})
        return [{"name": r["name"], "ref": r["ref"] or "", "phone": r["phone"] or "", "city": r["city"] or "",
                 "roles": (["customer"] if r["customer_rank"] else []) + (["supplier"] if r["supplier_rank"] else [])} for r in rows]

    def items(self) -> list[dict]:
        rows = self.call("product.product", "search_read", [[["sale_ok", "=", True]]],
                         {"fields": ["name", "default_code", "uom_id", "list_price", "standard_price"]})
        return [{"name": r["name"], "ref": r["default_code"] or "", "uom": (r["uom_id"] or [0, "Units"])[1],
                 "sale_price": r["list_price"], "cost_price": r["standard_price"]} for r in rows]

    def stock_levels(self) -> list[dict]:
        prods = self.call("product.product", "search_read", [[["default_code", "like", "I-"]]], {"fields": ["name", "qty_available", "uom_id"]})
        return [{"item": p["name"], "qty": p["qty_available"], "uom": p["uom_id"][1], "ref_url": self.link("product.product", p["id"])} for p in prods]


def _note(prov, aliases: list[str] | None = None) -> str:
    cites = "; ".join(f"{p.file} · {p.location}" for p in (prov or [])[:5])
    al = f" Also written as: {', '.join(aliases[:6])}." if aliases else ""
    return f"Created by Zariya AI. Source: {cites}.{al}"
