"""Microsoft Dynamics 365 Business Central API v2.0 adapter. Tier: connector (needs a BC sandbox environment)."""
from __future__ import annotations

from ..canonical import Item, Party, Payment, PurchaseDoc, SalesDoc
from . import http
from .base import ERPAdapter, ErpRef, SkillPack
from .common import OAuth2, note

SKILL = SkillPack(
    erp="dynamics_bc", display_name="Microsoft Dynamics 365 Business Central", tier="connector",
    api="REST https://api.businesscentral.dynamics.com/v2.0/<tenant>/<environment>/api/v2.0/companies(<id>)",
    auth="Entra ID app (client credentials): tenant_id, client_id, client_secret, environment, company_id; app registered in BC",
    mapping={"Party": "customers / vendors", "Item": "items (type Inventory)", "SalesDoc": "salesInvoices + salesInvoiceLines, then Microsoft.NAV.post",
             "PurchaseDoc": "purchaseInvoices + lines, then post", "Payment": "customerPaymentJournals(...)/customerPayments"},
    required_fields={"salesInvoices": ["customerId", "invoiceDate"], "salesInvoiceLines": ["lineType", "itemId", "quantity", "unitPrice"]},
    quirks=["externalDocumentNumber holds the canonical id", "Posting is a bound action: POST .../Microsoft.NAV.post",
            "Payments go through a payment journal; a journal batch must exist (default 'GENERAL' or set payment_journal)",
            "Customer payment amounts are entered as negative (credit) amounts", "displayName max 100 chars"],
    docs=["https://learn.microsoft.com/en-us/dynamics365/business-central/dev-itpro/api-reference/v2.0/"],
    status_note="Built from official API v2.0 docs; needs a BC sandbox + Entra app to test.")


class DynamicsBCAdapter(ERPAdapter):
    key, skill = "dynamics_bc", SKILL

    def __init__(self, creds: dict, persist=None):
        super().__init__(creds)
        t, env = creds["tenant_id"], creds.get("environment", "sandbox")
        self.base = f"https://api.businesscentral.dynamics.com/v2.0/{t}/{env}/api/v2.0/companies({creds['company_id']})"
        self.oauth = OAuth2(f"https://login.microsoftonline.com/{t}/oauth2/v2.0/token", creds, basic=False, grant="client_credentials",
                            scope="https://api.businesscentral.dynamics.com/.default")

    def call(self, method, path, body=None, params=None):
        return http.request(method, self.base + path, params=params, json_body=body, headers={"Authorization": f"Bearer {self.oauth.token()}"})

    def find(self, entity, flt):
        return self.call("GET", f"/{entity}", params={"$filter": flt}).get("value", [])

    def _ref(self, model, id_, label):
        return ErpRef(self.key, model, id_, f"https://businesscentral.dynamics.com/{self.creds['tenant_id']}/{self.creds.get('environment', 'sandbox')}", label)

    def health(self):
        return {"ok": True, "company": self.call("GET", "")["name"]}

    @staticmethod
    def _s(v: str) -> str:
        return v.replace("'", "''")

    def upsert_party(self, p: Party) -> ErpRef:
        ent = "vendors" if p.roles == ["supplier"] else "customers"
        found = self.find(ent, f"displayName eq '{self._s(p.name[:100])}'")
        if found:
            return self._ref(ent, found[0]["id"], p.name)
        r = self.call("POST", f"/{ent}", {"displayName": p.name[:100], "phoneNumber": (p.phone or "")[:30], "city": (p.city or "")[:30]})
        return self._ref(ent, r["id"], p.name)

    def upsert_item(self, i: Item) -> ErpRef:
        found = self.find("items", f"displayName eq '{self._s(i.name[:100])}'")
        if found:
            return self._ref("items", found[0]["id"], i.name)
        r = self.call("POST", "/items", {"displayName": i.name[:100], "type": "Inventory", "unitPrice": i.sale_price or 0, "unitCost": i.cost_price or 0})
        return self._ref("items", r["id"], i.name)

    def _doc(self, ent, party_key, d, party, items):
        found = self.find(ent, f"externalDocumentNumber eq '{d.id}'") if ent == "salesInvoices" else self.find(ent, f"vendorInvoiceNumber eq '{d.id}'")
        if found:
            return found[0]
        hdr = {party_key: party.id, "invoiceDate": d.date, "postingDate": d.date}
        hdr["externalDocumentNumber" if ent == "salesInvoices" else "vendorInvoiceNumber"] = d.id
        doc = self.call("POST", f"/{ent}", hdr)
        lines = "salesInvoiceLines" if ent == "salesInvoices" else "purchaseInvoiceLines"
        for l in d.lines:
            self.call("POST", f"/{ent}({doc['id']})/{lines}", {"lineType": "Item", "itemId": items[l.item_id].id, "quantity": l.qty,
                                                                "unitPrice" if ent == "salesInvoices" else "directUnitCost": l.rate})
        self.call("POST", f"/{ent}({doc['id']})/Microsoft.NAV.post")
        return doc

    def _journal(self) -> str:
        code = self.creds.get("payment_journal", "GENERAL")
        j = self.find("customerPaymentJournals", f"code eq '{code}'")
        return j[0]["id"] if j else self.call("POST", "/customerPaymentJournals", {"code": code, "displayName": "Zariya AI payments"})["id"]

    def create_sale(self, d: SalesDoc, party, items, live=False) -> ErpRef:
        doc = self._doc("salesInvoices", "customerId", d, party, items)
        if d.paid:
            self.call("POST", f"/customerPaymentJournals({self._journal()})/customerPayments",
                      {"customerId": party.id, "postingDate": d.date, "amount": -abs(d.paid), "documentNumber": d.id[-20:],
                       "description": f"Zariya AI {d.id}"[:100]})
        return self._ref("salesInvoices", doc["id"], f"Sales invoice {d.total:g}")

    def create_purchase(self, d: PurchaseDoc, party, items) -> ErpRef:
        return self._ref("purchaseInvoices", self._doc("purchaseInvoices", "vendorId", d, party, items)["id"], f"Purchase invoice {d.total:g}")

    def record_payment(self, p: Payment, party) -> ErpRef:
        if p.direction != "in":
            raise NotImplementedError("dynamics_bc: vendor payments need a vendorPaymentJournal; not in this connector tier")
        r = self.call("POST", f"/customerPaymentJournals({self._journal()})/customerPayments",
                      {"customerId": party.id, "postingDate": p.date, "amount": -abs(p.amount), "documentNumber": p.id[-20:],
                       "description": note(p.provenance, p.id, None, 100)})
        return self._ref("customerPayments", r["id"], f"Payment {p.amount:g} (in journal, post in BC)")

    def receivables(self):
        rows = self.call("GET", "/agedAccountsReceivables").get("value", [])
        return sorted([{"party": r["name"], "amount": float(r["balanceDue"]), "ref_url": ""} for r in rows if r.get("name") and float(r.get("balanceDue", 0)) > 0],
                      key=lambda x: -x["amount"])
