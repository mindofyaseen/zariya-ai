"""SAP Business One Service Layer (OData v4) adapter. Tier: connector (needs a partner/demo B1 server)."""
from __future__ import annotations

from ..canonical import Item, Party, Payment, PurchaseDoc, SalesDoc
from . import http
from .base import ERPAdapter, ErpRef, SkillPack
from .common import note

SKILL = SkillPack(
    erp="sap_b1", display_name="SAP Business One (Service Layer)", tier="connector",
    api="Service Layer https://<host>:50000/b1s/v2 (OData v4)",
    auth="Session login: service_layer_url, company_db, username, password (B1SESSION cookie, 30 min)",
    mapping={"Party": "BusinessPartners (cCustomer / cSupplier)", "Item": "Items", "SalesDoc": "Invoices (A/R)",
             "PurchaseDoc": "PurchaseInvoices (A/P)", "Payment": "IncomingPayments / VendorPayments (CashSum)"},
    required_fields={"Invoices": ["CardCode", "DocumentLines[].ItemCode", "Quantity", "UnitPrice"]},
    quirks=["CardCode/ItemCode are user keys (max 15/50 chars): we derive them from the canonical id",
            "NumAtCard holds the canonical id for idempotency", "Self-signed certs are common on B1 servers",
            "No public cloud sandbox: needs an SAP partner or customer system"],
    docs=["https://help.sap.com/docs/SAP_BUSINESS_ONE_VERSION_FOR_SAP_HANA/0d2533ad95ba4ad7a702e83570e21c32/"],
    status_note="Built from Service Layer docs; needs access to a B1 server to test.")


class SAPB1Adapter(ERPAdapter):
    key, skill = "sap_b1", SKILL

    def __init__(self, creds: dict, persist=None):
        super().__init__(creds)
        self.base = creds["service_layer_url"].rstrip("/")
        self._cookie: str | None = None

    def _login(self):
        r = http.request("POST", f"{self.base}/Login", json_body={"CompanyDB": self.creds["company_db"], "UserName": self.creds["username"],
                                                               "Password": self.creds["password"]})
        self._cookie = f"B1SESSION={r['SessionId']}"

    def call(self, method, path, body=None, params=None):
        if not self._cookie:
            self._login()
        try:
            return http.request(method, self.base + path, params=params, json_body=body, headers={"Cookie": self._cookie})
        except http.HttpError as e:
            if e.status != 401:
                raise
            self._login()
            return http.request(method, self.base + path, params=params, json_body=body, headers={"Cookie": self._cookie})

    def _ref(self, model, id_, label):
        return ErpRef(self.key, model, str(id_), f"{self.base}/{model}({id_!r})".replace('"', "'"), label)

    def health(self):
        self.call("GET", "/BusinessPartners", params={"$top": 1, "$select": "CardCode"})
        return {"ok": True, "company_db": self.creds["company_db"]}

    def upsert_party(self, p: Party) -> ErpRef:
        code = ("V" if p.roles == ["supplier"] else "C") + p.id[2:16]
        code = code[:15]
        found = self.call("GET", "/BusinessPartners", params={"$filter": f"CardCode eq '{code}'", "$select": "CardCode"}).get("value", [])
        if found:
            return self._ref("BusinessPartners", code, p.name)
        self.call("POST", "/BusinessPartners", {"CardCode": code, "CardName": p.name[:100], "CardType": "cSupplier" if code[0] == "V" else "cCustomer",
                                                "Cellular": p.phone, "City": p.city, "FreeText": note(p.provenance, p.id, p.aliases)})
        return self._ref("BusinessPartners", code, p.name)

    def upsert_item(self, i: Item) -> ErpRef:
        code = i.id[:50]
        found = self.call("GET", "/Items", params={"$filter": f"ItemCode eq '{code}'", "$select": "ItemCode"}).get("value", [])
        if not found:
            self.call("POST", "/Items", {"ItemCode": code, "ItemName": i.name[:100], "InventoryItem": "tYES", "SalesItem": "tYES",
                                         "PurchaseItem": "tYES", "SalesUnit": i.uom, "User_Text": note(i.provenance, i.id)})
        return self._ref("Items", code, i.name)

    def _doc(self, entity, d, party, items):
        found = self.call("GET", f"/{entity}", params={"$filter": f"NumAtCard eq '{d.id}'", "$select": "DocEntry"}).get("value", [])
        if found:
            return found[0]["DocEntry"]
        r = self.call("POST", f"/{entity}", {"CardCode": party.id, "DocDate": d.date, "DocDueDate": d.date, "NumAtCard": d.id,
                                             "Comments": note(d.provenance, d.id)[:254],
                                             "DocumentLines": [{"ItemCode": items[l.item_id].id, "Quantity": l.qty, "UnitPrice": l.rate} for l in d.lines]})
        return r["DocEntry"]

    def create_sale(self, d: SalesDoc, party, items, live=False) -> ErpRef:
        de = self._doc("Invoices", d, party, items)
        if d.paid:
            self.call("POST", "/IncomingPayments", {"CardCode": party.id, "DocDate": d.date, "CashSum": d.paid, "CounterReference": f"{d.id[-8:]}P",
                                                    "PaymentInvoices": [{"DocEntry": de, "SumApplied": min(d.paid, d.total), "InvoiceType": "it_Invoice"}]})
        return self._ref("Invoices", de, f"A/R Invoice {d.total:g}")

    def create_purchase(self, d: PurchaseDoc, party, items) -> ErpRef:
        return self._ref("PurchaseInvoices", self._doc("PurchaseInvoices", d, party, items), f"A/P Invoice {d.total:g}")

    def record_payment(self, p: Payment, party) -> ErpRef:
        entity = "IncomingPayments" if p.direction == "in" else "VendorPayments"
        r = self.call("POST", f"/{entity}", {"CardCode": party.id, "DocDate": p.date, "CashSum": p.amount, "Remarks": note(p.provenance, p.id)[:254]})
        return self._ref(entity, r["DocEntry"], f"Payment {p.amount:g}")

    def receivables(self):
        rows = self.call("GET", "/BusinessPartners", params={"$filter": "CardType eq 'cCustomer' and CurrentAccountBalance gt 0",
                                                             "$select": "CardName,CurrentAccountBalance"}).get("value", [])
        return sorted([{"party": r["CardName"], "amount": r["CurrentAccountBalance"], "ref_url": ""} for r in rows], key=lambda x: -x["amount"])
