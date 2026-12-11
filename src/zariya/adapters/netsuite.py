"""Oracle NetSuite SuiteTalk REST adapter with Token-Based Authentication (OAuth 1.0a, HMAC-SHA256).
Tier: connector (needs a NetSuite account / SDN sandbox)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
import urllib.parse

from ..canonical import Item, Party, Payment, PurchaseDoc, SalesDoc
from . import http
from .base import ERPAdapter, ErpRef, SkillPack
from .common import note

SKILL = SkillPack(
    erp="netsuite", display_name="Oracle NetSuite", tier="connector",
    api="SuiteTalk REST https://<account>.suitetalk.api.netsuite.com/services/rest/record/v1 + SuiteQL",
    auth="TBA (OAuth 1.0a HMAC-SHA256): account_id, consumer_key, consumer_secret, token_id, token_secret",
    mapping={"Party": "customer / vendor (externalId = canonical id)", "Item": "nonInventorySaleItem", "SalesDoc": "invoice",
             "PurchaseDoc": "vendorBill", "Payment": "customerPayment / vendorPayment"},
    required_fields={"invoice": ["entity", "item.items[].item", "quantity", "rate"]},
    quirks=["PUT /<record>/eid:<externalId> is a native upsert: re-runs never duplicate",
            "Creates return 204 + Location header, so we read back via eid:", "Account id with underscore becomes a hyphen in the host",
            "Subsidiary is required on OneWorld accounts (set subsidiary_id in the secret)"],
    docs=["https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/chapter_1540391670.html"],
    status_note="Built from SuiteTalk REST docs; needs a NetSuite sandbox to test.")


def _enc(s: str) -> str:
    return urllib.parse.quote(str(s), safe="~-._")


class NetSuiteAdapter(ERPAdapter):
    key, skill = "netsuite", SKILL

    def __init__(self, creds: dict, persist=None):
        super().__init__(creds)
        acct = creds["account_id"]
        self.host = f"https://{acct.lower().replace('_', '-')}.suitetalk.api.netsuite.com"
        self.realm = acct.upper()

    def _auth(self, method: str, url: str) -> str:
        base_url, _, query = url.partition("?")
        oauth = {"oauth_consumer_key": self.creds["consumer_key"], "oauth_token": self.creds["token_id"],
                 "oauth_signature_method": "HMAC-SHA256", "oauth_timestamp": str(int(time.time())),
                 "oauth_nonce": secrets.token_hex(12), "oauth_version": "1.0"}
        params = list(oauth.items()) + urllib.parse.parse_qsl(query)
        norm = "&".join(f"{_enc(k)}={_enc(v)}" for k, v in sorted((_enc(k), _enc(v)) for k, v in params))
        base = "&".join([method.upper(), _enc(base_url), _enc(norm)])
        key = f"{_enc(self.creds['consumer_secret'])}&{_enc(self.creds['token_secret'])}"
        oauth["oauth_signature"] = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha256).digest()).decode()
        return f'OAuth realm="{self.realm}", ' + ", ".join(f'{k}="{_enc(v)}"' for k, v in oauth.items())

    def call(self, method, path, body=None, params=None, prefer=None):
        url = self.host + path + (("?" + urllib.parse.urlencode(params)) if params else "")
        h = {"Authorization": self._auth(method, url)}
        if prefer:
            h["Prefer"] = prefer
        return http.request(method, url, headers=h, json_body=body)

    def rec(self, method, record, body=None, ext=None):
        return self.call(method, f"/services/rest/record/v1/{record}" + (f"/eid:{ext}" if ext else ""), body)

    def suiteql(self, q: str) -> list[dict]:
        return self.call("POST", "/services/rest/query/v1/suiteql", {"q": q}, prefer="transient").get("items", [])

    def _upsert(self, record, ext, body, label) -> ErpRef:
        if self.creds.get("subsidiary_id") and record in ("customer", "vendor", "nonInventorySaleItem"):
            body.setdefault("subsidiary", {"id": self.creds["subsidiary_id"]})
        self.rec("PUT", record, body, ext)
        got = self.rec("GET", record, ext=ext)
        ui = {"customer": "entity/custjob", "vendor": "entity/vendor", "invoice": "transactions/custinvc", "vendorBill": "transactions/vendbill",
              "customerPayment": "transactions/custpymt", "vendorPayment": "transactions/vendpymt", "nonInventorySaleItem": "item/item"}[record]
        app = self.host.replace("suitetalk.api", "app")
        return ErpRef(self.key, record, str(got["id"]), f"{app}/app/common/{ui}.nl?id={got['id']}", label)

    def health(self):
        self.suiteql("SELECT id FROM subsidiary FETCH FIRST 1 ROWS ONLY")
        return {"ok": True, "account": self.realm}

    def upsert_party(self, p: Party) -> ErpRef:
        rec = "vendor" if p.roles == ["supplier"] else "customer"
        return self._upsert(rec, p.id, {"companyName": p.name, "phone": p.phone, "comments": note(p.provenance, p.id, p.aliases, 999)}, p.name)

    def upsert_item(self, i: Item) -> ErpRef:
        return self._upsert("nonInventorySaleItem", i.id, {"itemId": i.name[:60], "displayName": i.name, "salesDescription": note(i.provenance, i.id, None, 999)}, i.name)

    def _lines(self, d, items):
        return {"items": [{"item": {"id": items[l.item_id].id}, "quantity": l.qty, "rate": l.rate} for l in d.lines]}

    def create_sale(self, d: SalesDoc, party, items, live=False) -> ErpRef:
        ref = self._upsert("invoice", d.id, {"entity": {"id": party.id}, "tranDate": d.date, "memo": note(d.provenance, d.id, None, 999),
                                             "item": self._lines(d, items)}, f"Invoice {d.total:g}")
        if d.paid:
            self._upsert("customerPayment", f"{d.id}-PAY", {"customer": {"id": party.id}, "payment": d.paid, "tranDate": d.date,
                                                            "apply": {"items": [{"doc": {"id": ref.id}, "apply": True, "amount": min(d.paid, d.total)}]}},
                         f"Payment {d.paid:g}")
        return ref

    def create_purchase(self, d: PurchaseDoc, party, items) -> ErpRef:
        return self._upsert("vendorBill", d.id, {"entity": {"id": party.id}, "tranDate": d.date, "memo": note(d.provenance, d.id, None, 999),
                                                 "item": self._lines(d, items)}, f"Bill {d.total:g}")

    def record_payment(self, p: Payment, party) -> ErpRef:
        if p.direction == "in":
            return self._upsert("customerPayment", p.id, {"customer": {"id": party.id}, "payment": p.amount, "tranDate": p.date,
                                                          "memo": note(p.provenance, p.id, None, 999)}, f"Payment {p.amount:g}")
        return self._upsert("vendorPayment", p.id, {"entity": {"id": party.id}, "total": p.amount, "tranDate": p.date,
                                                    "memo": note(p.provenance, p.id, None, 999)}, f"Payment {p.amount:g}")

    def receivables(self):
        rows = self.suiteql("SELECT BUILTIN.DF(entity) AS party, SUM(foreignamountunpaid) AS amount FROM transaction "
                            "WHERE type = 'CustInvc' GROUP BY BUILTIN.DF(entity) HAVING SUM(foreignamountunpaid) > 0")
        return sorted([{"party": r["party"], "amount": float(r["amount"]), "ref_url": ""} for r in rows], key=lambda x: -x["amount"])
