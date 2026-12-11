"""Zoho Books REST v3 adapter. Tier: connector (built from official docs, awaiting a live org to test)."""
from __future__ import annotations

from ..canonical import Item, Party, Payment, PurchaseDoc, SalesDoc
from . import http
from .base import ERPAdapter, ErpRef, SkillPack
from .common import OAuth2, note

SKILL = SkillPack(
    erp="zoho_books", display_name="Zoho Books", tier="connector",
    api="REST v3 https://www.zohoapis.<dc>/books/v3 (?organization_id=)",
    auth="OAuth2 self-client: client_id, client_secret, refresh_token, organization_id, data center (com|in|eu|com.au)",
    mapping={"Party": "contacts (contact_type customer|vendor)", "Item": "items (product_type goods)",
             "SalesDoc": "invoices (marked sent)", "PurchaseDoc": "bills", "Payment": "customerpayments / vendorpayments"},
    required_fields={"invoices": ["customer_id", "date", "line_items[].item_id", "quantity", "rate"]},
    quirks=["Data-center specific hosts (zohoapis.com vs .in vs .eu)", "reference_number holds the Zariya canonical id",
            "Draft invoices do not count as receivables until marked sent"],
    docs=["https://www.zoho.com/books/api/v3/introduction/"],
    status_note="Built from official API docs; not yet run against a live Zoho org (needs your credentials).")


class ZohoBooksAdapter(ERPAdapter):
    key, skill = "zoho_books", SKILL

    def __init__(self, creds: dict, persist=None):
        super().__init__(creds)
        dc = creds.get("dc", "com")
        self.base = f"https://www.zohoapis.{dc}/books/v3"
        self.org = creds["organization_id"]
        self.oauth = OAuth2(f"https://accounts.zoho.{dc}/oauth/v2/token", creds, basic=False, persist=persist)

    def _h(self):
        return {"Authorization": f"Zoho-oauthtoken {self.oauth.token()}"}

    def call(self, method, path, params=None, body=None):
        p = {"organization_id": self.org, **(params or {})}
        return http.request(method, self.base + path, headers=self._h(), params=p, json_body=body)

    def _ref(self, model, id_, label):
        return ErpRef(self.key, model, str(id_), f"https://books.zoho.{self.creds.get('dc', 'com')}/app/{self.org}#/{model}/{id_}", label)

    def health(self):
        o = self.call("GET", f"/organizations/{self.org}")
        return {"ok": True, "org": o["organization"]["name"]}

    def upsert_party(self, p: Party) -> ErpRef:
        ctype = "vendor" if p.roles == ["supplier"] else "customer"
        found = self.call("GET", "/contacts", {"contact_name": p.name}).get("contacts", [])
        if found:
            return self._ref("contacts", found[0]["contact_id"], p.name)
        c = self.call("POST", "/contacts", body={"contact_name": p.name, "contact_type": ctype, "notes": note(p.provenance, p.id, p.aliases),
                                                 **({"contact_persons": [{"first_name": p.name[:100], "mobile": p.phone}]} if p.phone else {})})
        return self._ref("contacts", c["contact"]["contact_id"], p.name)

    def upsert_item(self, i: Item) -> ErpRef:
        found = self.call("GET", "/items", {"name": i.name}).get("items", [])
        if found:
            return self._ref("inventory/items", found[0]["item_id"], i.name)
        r = self.call("POST", "/items", body={"name": i.name, "rate": i.sale_price or 0, "purchase_rate": i.cost_price or 0, "unit": i.uom,
                                              "product_type": "goods", "description": note(i.provenance, i.id)[:2000]})
        return self._ref("inventory/items", r["item"]["item_id"], i.name)

    def _lines(self, d, items):
        return [{"item_id": items[l.item_id].id, "quantity": l.qty, "rate": l.rate} for l in d.lines]

    def create_sale(self, d: SalesDoc, party, items, live=False) -> ErpRef:
        found = self.call("GET", "/invoices", {"reference_number": d.id}).get("invoices", [])
        if found:
            return self._ref("invoices", found[0]["invoice_id"], f"Invoice {d.total:g}")
        inv = self.call("POST", "/invoices", body={"customer_id": party.id, "date": d.date, "reference_number": d.id,
                                                   "notes": note(d.provenance, d.id)[:2000], "line_items": self._lines(d, items)})["invoice"]
        self.call("POST", f"/invoices/{inv['invoice_id']}/status/sent")
        if d.paid:
            self.call("POST", "/customerpayments", body={"customer_id": party.id, "payment_mode": "cash", "amount": d.paid, "date": d.date,
                                                         "reference_number": f"{d.id}-PAY",
                                                         "invoices": [{"invoice_id": inv["invoice_id"], "amount_applied": min(d.paid, d.total)}]})
        return self._ref("invoices", inv["invoice_id"], f"Invoice {d.total:g}")

    def create_purchase(self, d: PurchaseDoc, party, items) -> ErpRef:
        found = self.call("GET", "/bills", {"bill_number": d.id}).get("bills", [])
        if found:
            return self._ref("bills", found[0]["bill_id"], f"Bill {d.total:g}")
        b = self.call("POST", "/bills", body={"vendor_id": party.id, "bill_number": d.id, "date": d.date,
                                              "notes": note(d.provenance, d.id)[:2000], "line_items": self._lines(d, items)})["bill"]
        return self._ref("bills", b["bill_id"], f"Bill {d.total:g}")

    def record_payment(self, p: Payment, party) -> ErpRef:
        path, key = ("/customerpayments", "payment") if p.direction == "in" else ("/vendorpayments", "vendorpayment")
        body = {"payment_mode": "cash", "amount": p.amount, "date": p.date, "reference_number": p.id, "description": note(p.provenance, p.id)[:500]}
        body["customer_id" if p.direction == "in" else "vendor_id"] = party.id
        r = self.call("POST", path, body=body)
        return self._ref(path.strip("/"), r[key]["payment_id"], f"Payment {p.amount:g}")

    def receivables(self):
        invs = self.call("GET", "/invoices", {"filter_by": "Status.Unpaid", "per_page": 200}).get("invoices", [])
        bal: dict[str, float] = {}
        for i in invs:
            bal[i["customer_name"]] = bal.get(i["customer_name"], 0) + float(i.get("balance", 0))
        return sorted([{"party": k, "amount": round(v, 2), "ref_url": ""} for k, v in bal.items()], key=lambda x: -x["amount"])
