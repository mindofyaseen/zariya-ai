"""Salesforce REST adapter. Salesforce is a CRM, not an accounting ERP: we map honestly.
Tier: connector (built from official docs, awaiting a Developer Edition org)."""
from __future__ import annotations

from ..canonical import Item, Party, Payment, SalesDoc
from . import http
from .base import ERPAdapter, ErpRef, SkillPack
from .common import OAuth2, note

API = "v62.0"
SKILL = SkillPack(
    erp="salesforce", display_name="Salesforce (Sales Cloud)", tier="connector",
    api=f"REST /services/data/{API}/sobjects, SOQL /query",
    auth="OAuth2 client-credentials flow on a Connected App: instance_url, client_id, client_secret",
    mapping={"Party": "Account", "Item": "Product2", "SalesDoc": "Opportunity (StageName Closed Won, Amount = total)",
             "Payment": "Task on the Account (Salesforce has no receivables ledger)"},
    required_fields={"Opportunity": ["Name", "StageName", "CloseDate"]},
    quirks=["No native AR/stock: udhaar and stock stay in the accounting ERP; we do not fake them",
            "Opportunity lines need Pricebook entries, so line detail is kept in Description",
            "Client-credentials flow needs a 'Run As' user on the Connected App"],
    docs=["https://developer.salesforce.com/docs/atlas.en-us.api_rest.meta/api_rest/"],
    status_note="CRM-level sync only (accounts, products, won deals). Built from docs; needs a Developer Edition org to test.")


def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


class SalesforceAdapter(ERPAdapter):
    key, skill = "salesforce", SKILL

    def __init__(self, creds: dict, persist=None):
        super().__init__(creds)
        self.inst = creds["instance_url"].rstrip("/")
        self.oauth = OAuth2(f"{self.inst}/services/oauth2/token", creds, basic=False, grant="client_credentials")

    def call(self, method, path, body=None, params=None):
        return http.request(method, f"{self.inst}/services/data/{API}{path}", params=params, json_body=body,
                            headers={"Authorization": f"Bearer {self.oauth.token()}"})

    def soql(self, q):
        return self.call("GET", "/query", params={"q": q})["records"]

    def _ref(self, model, id_, label):
        return ErpRef(self.key, model, id_, f"{self.inst}/lightning/r/{model}/{id_}/view", label)

    def health(self):
        return {"ok": True, "limits": bool(self.call("GET", "/limits"))}

    def upsert_party(self, p: Party) -> ErpRef:
        found = self.soql(f"SELECT Id FROM Account WHERE Name = '{_q(p.name)}' LIMIT 1")
        if found:
            return self._ref("Account", found[0]["Id"], p.name)
        r = self.call("POST", "/sobjects/Account", {"Name": p.name, "Phone": p.phone, "BillingCity": p.city,
                                                    "Type": "Customer" if "customer" in p.roles else "Vendor",
                                                    "Description": note(p.provenance, p.id, p.aliases, 32000)})
        return self._ref("Account", r["id"], p.name)

    def upsert_item(self, i: Item) -> ErpRef:
        found = self.soql(f"SELECT Id FROM Product2 WHERE ProductCode = '{_q(i.id)}' LIMIT 1")
        if found:
            return self._ref("Product2", found[0]["Id"], i.name)
        r = self.call("POST", "/sobjects/Product2", {"Name": i.name, "ProductCode": i.id, "IsActive": True,
                                                     "QuantityUnitOfMeasure": i.uom, "Description": note(i.provenance, i.id)[:4000]})
        return self._ref("Product2", r["id"], i.name)

    def create_sale(self, d: SalesDoc, party, items, live=False) -> ErpRef:
        name = f"Sale {d.date} [{d.id}]"
        found = self.soql(f"SELECT Id FROM Opportunity WHERE Name = '{_q(name)}' LIMIT 1")
        if found:
            return self._ref("Opportunity", found[0]["Id"], name)
        detail = "\n".join(f"{items[l.item_id].label}: {l.qty:g} {l.uom} x {l.rate:g} = {l.amount:g}" for l in d.lines)
        r = self.call("POST", "/sobjects/Opportunity", {"Name": name, "AccountId": party.id, "StageName": "Closed Won", "CloseDate": d.date,
                                                        "Amount": d.total, "Description": f"{detail}\nPaid: {d.paid:g}\n{note(d.provenance, d.id)}"[:32000]})
        return self._ref("Opportunity", r["id"], name)

    def record_payment(self, p: Payment, party) -> ErpRef:
        r = self.call("POST", "/sobjects/Task", {"WhatId": party.id, "Subject": f"Payment {'received' if p.direction == 'in' else 'made'}: Rs {p.amount:,.0f}",
                                                 "ActivityDate": p.date, "Status": "Completed", "Description": note(p.provenance, p.id)})
        return self._ref("Task", r["id"], f"Payment note {p.amount:g}")

    def sales_lines(self):
        rows = self.soql("SELECT Id, Name, Account.Name, CloseDate, Amount FROM Opportunity WHERE IsWon = true ORDER BY CloseDate")
        return [{"date": r["CloseDate"], "party": (r.get("Account") or {}).get("Name"), "item": "(deal)", "qty": 1, "amount": r["Amount"],
                 "doc": r["Name"], "ref_url": f"{self.inst}/lightning/r/Opportunity/{r['Id']}/view"} for r in rows]
