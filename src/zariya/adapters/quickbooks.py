"""QuickBooks Online Accounting API v3 adapter. Tier: connector (built from official docs, awaiting sandbox creds)."""
from __future__ import annotations

from ..canonical import Item, Party, Payment, PurchaseDoc, SalesDoc
from . import http
from .base import ERPAdapter, ErpRef, SkillPack
from .common import OAuth2, note

SKILL = SkillPack(
    erp="quickbooks", display_name="QuickBooks Online", tier="connector",
    api="REST v3 https://(sandbox-)quickbooks.api.intuit.com/v3/company/<realmId> (minorversion=75)",
    auth="OAuth2: client_id, client_secret, refresh_token (rotates; written back to Secrets Manager), realm_id, sandbox true/false",
    mapping={"Party": "Customer / Vendor", "Item": "Item (Type NonInventory, IncomeAccountRef)", "SalesDoc": "Invoice",
             "PurchaseDoc": "Bill (ItemBasedExpenseLineDetail)", "Payment": "Payment / BillPayment"},
    required_fields={"Invoice": ["CustomerRef", "Line[].SalesItemLineDetail.ItemRef", "Line[].Amount"]},
    quirks=["DocNumber max 21 chars: we store the canonical id in PrivateNote and a short DocNumber",
            "Refresh tokens rotate every ~24h: must persist the new one", "Inventory items need asset/expense accounts + QtyOnHand; we use NonInventory",
            "Query language is SQL-like and needs single quotes escaped"],
    docs=["https://developer.intuit.com/app/developer/qbo/docs/api/accounting/all-entities/invoice"],
    status_note="Built from official API docs; run against your Intuit sandbox once credentials are shared.")


def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


class QuickBooksAdapter(ERPAdapter):
    key, skill = "quickbooks", SKILL

    def __init__(self, creds: dict, persist=None):
        super().__init__(creds)
        host = "sandbox-quickbooks.api.intuit.com" if creds.get("sandbox", True) else "quickbooks.api.intuit.com"
        self.base = f"https://{host}/v3/company/{creds['realm_id']}"
        self.oauth = OAuth2("https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer", creds, persist=persist)
        self._income: str | None = None

    def call(self, method, path, body=None, params=None):
        return http.request(method, self.base + path, headers={"Authorization": f"Bearer {self.oauth.token()}"},
                            params={"minorversion": 75, **(params or {})}, json_body=body)

    def query(self, q: str) -> list[dict]:
        r = self.call("GET", "/query", params={"query": q})["QueryResponse"]
        return next((v for k, v in r.items() if isinstance(v, list)), [])

    def _ref(self, model, id_, label):
        host = "sandbox.qbo.intuit.com" if self.creds.get("sandbox", True) else "qbo.intuit.com"
        return ErpRef(self.key, model, str(id_), f"https://{host}/app/{model.lower()}?txnId={id_}", label)

    def health(self):
        info = self.call("GET", f"/companyinfo/{self.creds['realm_id']}")
        return {"ok": True, "company": info["CompanyInfo"]["CompanyName"]}

    def income_account(self) -> str:
        if not self._income:
            self._income = self.query("select Id from Account where AccountType = 'Income' maxresults 1")[0]["Id"]
        return self._income

    def upsert_party(self, p: Party) -> ErpRef:
        ent = "Vendor" if p.roles == ["supplier"] else "Customer"
        found = self.query(f"select Id from {ent} where DisplayName = '{_q(p.name)}'")
        if found:
            return self._ref(ent, found[0]["Id"], p.name)
        body = {"DisplayName": p.name[:100], "Notes": note(p.provenance, p.id, p.aliases, 4000)}
        if p.phone:
            body["PrimaryPhone"] = {"FreeFormNumber": p.phone}
        r = self.call("POST", f"/{ent.lower()}", body)
        return self._ref(ent, r[ent]["Id"], p.name)

    def upsert_item(self, i: Item) -> ErpRef:
        found = self.query(f"select Id from Item where Name = '{_q(i.name[:100])}'")
        if found:
            return self._ref("Item", found[0]["Id"], i.name)
        r = self.call("POST", "/item", {"Name": i.name[:100], "Type": "NonInventory", "UnitPrice": i.sale_price or 0,
                                        "PurchaseCost": i.cost_price or 0, "IncomeAccountRef": {"value": self.income_account()},
                                        "Description": note(i.provenance, i.id)[:4000]})
        return self._ref("Item", r["Item"]["Id"], i.name)

    def create_sale(self, d: SalesDoc, party, items, live=False) -> ErpRef:
        doc_no = d.id[-21:]
        found = self.query(f"select Id from Invoice where DocNumber = '{doc_no}'")
        if found:
            return self._ref("Invoice", found[0]["Id"], f"Invoice {d.total:g}")
        lines = [{"DetailType": "SalesItemLineDetail", "Amount": l.amount,
                  "SalesItemLineDetail": {"ItemRef": {"value": items[l.item_id].id}, "Qty": l.qty, "UnitPrice": l.rate}} for l in d.lines]
        inv = self.call("POST", "/invoice", {"CustomerRef": {"value": party.id}, "TxnDate": d.date, "DocNumber": doc_no,
                                             "PrivateNote": note(d.provenance, d.id)[:4000], "Line": lines})["Invoice"]
        if d.paid:
            self.call("POST", "/payment", {"CustomerRef": {"value": party.id}, "TotalAmt": d.paid, "TxnDate": d.date,
                                           "Line": [{"Amount": min(d.paid, d.total), "LinkedTxn": [{"TxnId": inv["Id"], "TxnType": "Invoice"}]}]})
        return self._ref("Invoice", inv["Id"], f"Invoice {d.total:g}")

    def create_purchase(self, d: PurchaseDoc, party, items) -> ErpRef:
        doc_no = d.id[-21:]
        found = self.query(f"select Id from Bill where DocNumber = '{doc_no}'")
        if found:
            return self._ref("Bill", found[0]["Id"], f"Bill {d.total:g}")
        lines = [{"DetailType": "ItemBasedExpenseLineDetail", "Amount": l.amount,
                  "ItemBasedExpenseLineDetail": {"ItemRef": {"value": items[l.item_id].id}, "Qty": l.qty, "UnitPrice": l.rate}} for l in d.lines]
        b = self.call("POST", "/bill", {"VendorRef": {"value": party.id}, "TxnDate": d.date, "DocNumber": doc_no,
                                        "PrivateNote": note(d.provenance, d.id)[:4000], "Line": lines})["Bill"]
        return self._ref("Bill", b["Id"], f"Bill {d.total:g}")

    def record_payment(self, p: Payment, party) -> ErpRef:
        if p.direction != "in":
            raise NotImplementedError("quickbooks: outgoing payments need a linked Bill (BillPayment); recorded as a note instead")
        r = self.call("POST", "/payment", {"CustomerRef": {"value": party.id}, "TotalAmt": p.amount, "TxnDate": p.date,
                                           "PaymentRefNum": p.id[-21:], "PrivateNote": note(p.provenance, p.id)[:4000]})
        return self._ref("Payment", r["Payment"]["Id"], f"Payment {p.amount:g}")

    def receivables(self):
        rows = self.query("select CustomerRef, Balance from Invoice where Balance > '0' maxresults 1000")
        bal: dict[str, float] = {}
        for r in rows:
            n = r["CustomerRef"].get("name", r["CustomerRef"]["value"])
            bal[n] = bal.get(n, 0) + float(r["Balance"])
        return sorted([{"party": k, "amount": round(v, 2), "ref_url": ""} for k, v in bal.items()], key=lambda x: -x["amount"])
