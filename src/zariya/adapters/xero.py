"""Xero Accounting API adapter. Tier: connector (built from official docs, awaiting a demo company)."""
from __future__ import annotations

from ..canonical import Item, Party, Payment, PurchaseDoc, SalesDoc
from . import http
from .base import ERPAdapter, ErpRef, SkillPack
from .common import OAuth2, note

SKILL = SkillPack(
    erp="xero", display_name="Xero", tier="connector",
    api="REST https://api.xero.com/api.xro/2.0 (header xero-tenant-id)",
    auth="OAuth2: client_id, client_secret, refresh_token (rotates; written back), tenant_id; optional sales_account (200), bank_account (090)",
    mapping={"Party": "Contacts", "Item": "Items (Code <= 30 chars)", "SalesDoc": "Invoices Type=ACCREC AUTHORISED",
             "PurchaseDoc": "Invoices Type=ACCPAY AUTHORISED", "Payment": "Payments (allocated to oldest open invoice)"},
    required_fields={"Invoices": ["Type", "Contact.ContactID", "LineItems[].Quantity", "UnitAmount", "AccountCode"]},
    quirks=["A Xero payment must point at an invoice: unallocated cash is applied to the oldest open invoice",
            "Item Code max 30 chars", "where= filters use C#-like syntax", "Demo Company resets every 28 days"],
    docs=["https://developer.xero.com/documentation/api/accounting/invoices"],
    status_note="Built from official API docs; run against the Xero Demo Company once credentials are shared.")


class XeroAdapter(ERPAdapter):
    key, skill = "xero", SKILL
    base = "https://api.xero.com/api.xro/2.0"

    def __init__(self, creds: dict, persist=None):
        super().__init__(creds)
        self.oauth = OAuth2("https://identity.xero.com/connect/token", creds, persist=persist)
        self.sales_acc, self.bank_acc = creds.get("sales_account", "200"), creds.get("bank_account", "090")
        self.purchase_acc = creds.get("purchase_account", "300")

    def call(self, method, path, body=None, params=None):
        return http.request(method, self.base + path, params=params, json_body=body,
                            headers={"Authorization": f"Bearer {self.oauth.token()}", "xero-tenant-id": self.creds["tenant_id"]})

    def _ref(self, model, id_, label):
        return ErpRef(self.key, model, id_, f"https://go.xero.com/app/{model.lower()}/{id_}", label)

    def health(self):
        return {"ok": True, "org": self.call("GET", "/Organisation")["Organisations"][0]["Name"]}

    def upsert_party(self, p: Party) -> ErpRef:
        safe = p.name.replace('"', "")
        found = self.call("GET", "/Contacts", params={"where": f'Name=="{safe}"'}).get("Contacts", [])
        if found:
            return self._ref("contacts", found[0]["ContactID"], p.name)
        c = {"Name": p.name, "AccountNumber": p.id[:50]}
        if p.phone:
            c["Phones"] = [{"PhoneType": "MOBILE", "PhoneNumber": p.phone}]
        r = self.call("POST", "/Contacts", {"Contacts": [c]})["Contacts"][0]
        return self._ref("contacts", r["ContactID"], p.name)

    def upsert_item(self, i: Item) -> ErpRef:
        code = i.id[:30]
        found = self.call("GET", "/Items", params={"where": f'Code=="{code}"'}).get("Items", [])
        if found:
            return self._ref("items", found[0]["ItemID"], i.name)
        r = self.call("POST", "/Items", {"Items": [{"Code": code, "Name": i.name[:50], "Description": i.name,
                                                    "SalesDetails": {"UnitPrice": i.sale_price or 0, "AccountCode": self.sales_acc}}]})["Items"][0]
        return self._ref("items", r["ItemID"], i.name)

    def _invoice(self, typ, d, party, items, acc):
        found = self.call("GET", "/Invoices", params={"where": f'Reference=="{d.id}"&&Type=="{typ}"'}).get("Invoices", [])
        if found:
            return found[0]
        lines = [{"Description": items[l.item_id].label, "Quantity": l.qty, "UnitAmount": l.rate, "AccountCode": acc} for l in d.lines]
        return self.call("POST", "/Invoices", {"Invoices": [{"Type": typ, "Contact": {"ContactID": party.id}, "Date": d.date, "DueDate": d.date,
                                                            "Reference": d.id, "Status": "AUTHORISED", "LineAmountTypes": "NoTax",
                                                            "LineItems": lines}]})["Invoices"][0]

    def create_sale(self, d: SalesDoc, party, items, live=False) -> ErpRef:
        inv = self._invoice("ACCREC", d, party, items, self.sales_acc)
        if d.paid and float(inv.get("AmountPaid", 0)) == 0:
            self.call("PUT", "/Payments", {"Invoice": {"InvoiceID": inv["InvoiceID"]}, "Account": {"Code": self.bank_acc},
                                           "Amount": min(d.paid, d.total), "Date": d.date, "Reference": f"{d.id}-PAY"})
        return self._ref("invoicing/view", inv["InvoiceID"], f"Invoice {d.total:g}")

    def create_purchase(self, d: PurchaseDoc, party, items) -> ErpRef:
        inv = self._invoice("ACCPAY", d, party, items, self.purchase_acc)
        return self._ref("accountspayable/view", inv["InvoiceID"], f"Bill {d.total:g}")

    def record_payment(self, p: Payment, party) -> ErpRef:
        typ = "ACCREC" if p.direction == "in" else "ACCPAY"
        open_inv = self.call("GET", "/Invoices", params={"where": f'Contact.ContactID==guid("{party.id}")&&Type=="{typ}"&&Status=="AUTHORISED"',
                                                         "order": "Date"}).get("Invoices", [])
        if not open_inv:
            raise RuntimeError("xero: no open invoice to apply this payment to (Xero needs one)")
        inv = open_inv[0]
        r = self.call("PUT", "/Payments", {"Invoice": {"InvoiceID": inv["InvoiceID"]}, "Account": {"Code": self.bank_acc},
                                           "Amount": min(p.amount, float(inv["AmountDue"])), "Date": p.date, "Reference": p.id})
        return self._ref("payments", r["Payments"][0]["PaymentID"], f"Payment {p.amount:g}")

    def receivables(self):
        invs = self.call("GET", "/Invoices", params={"where": 'Type=="ACCREC"&&Status=="AUTHORISED"'}).get("Invoices", [])
        bal: dict[str, float] = {}
        for i in invs:
            n = i["Contact"]["Name"]
            bal[n] = bal.get(n, 0) + float(i["AmountDue"])
        return sorted([{"party": k, "amount": round(v, 2), "ref_url": ""} for k, v in bal.items()], key=lambda x: -x["amount"])
