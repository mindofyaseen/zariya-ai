"""Dolibarr ERP/CRM adapter (REST API, /api/index.php, header DOLAPIKEY). Tier: deep, self-hosted on our ERP host.

Mapping: Party -> thirdparties (client / fournisseur), Item -> products, SalesDoc -> invoices (validated; cash
part paid against the invoice), PurchaseDoc -> supplierinvoices (validated), Payment in -> payments spread
over the customer's unpaid invoices (oldest first), Payment out -> supplier invoice payments, StockLevel ->
stockmovements to the default warehouse, OpeningBalance -> invoice with one free-text line.
The Zariya canonical id is kept in ref_client / ref_supplier / product ref so writes are idempotent."""
from __future__ import annotations

import calendar
import time
from datetime import datetime, timezone
from typing import Any

from ..canonical import Item, OpeningBalance, Party, Payment, PurchaseDoc, SalesDoc, StockLevel
from . import http
from .base import ERPAdapter, ErpRef, SkillPack
from .common import note

SKILL = SkillPack(
    erp="dolibarr", display_name="Dolibarr ERP/CRM", tier="deep",
    api="REST API /api/index.php (DOLAPIKEY header)", auth="API key of an integration user (Secrets Manager)",
    mapping={"Party": "thirdparties (client=1 / fournisseur=1)", "Item": "products (type 0, ref = canonical id)",
             "SalesDoc": "invoices (validated)", "PurchaseDoc": "supplierinvoices (validated)",
             "Payment": "invoices/paymentsdistributed (in) / supplierinvoices/{id}/payments (out)",
             "StockLevel": "stockmovements (default warehouse)", "OpeningBalance": "invoice line 'Opening balance (khata)'"},
    required_fields={"thirdparties": ["name", "client|fournisseur"], "products": ["ref", "label"],
                     "invoices": ["socid", "date", "lines[].qty", "lines[].subprice"]},
    quirks=["Dates are Unix timestamps", "Invoices are drafts until /validate; only validated invoices count as receivables",
            "Payments are always allocated to invoices (no free-floating customer payment)",
            "A bank/cash account is needed for payments; Zariya creates 'Cash (Zariya)' once",
            "Product ref is unique: Zariya uses the canonical item id (I-...) as ref",
            "Not safe for parallel writers: validate numbering collides (duplicate IN.. ref) -> Zariya writes one at a time"],
    docs=["https://wiki.dolibarr.org/index.php/Module_Web_Services_API_REST_(developer)"])

PAY_CASH = "LIQ"  # Dolibarr payment type code for cash


def _ts(d: str) -> int:
    """UTC midday of the date: the same calendar day in Pakistan (UTC+5) and on a UTC Lambda."""
    return calendar.timegm(datetime.strptime(d[:10], "%Y-%m-%d").timetuple()) + 12 * 3600


def _date(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return str(ts or "")[:10]


class DolibarrAdapter(ERPAdapter):
    key, skill = "dolibarr", SKILL
    max_threads = 1  # invoice numbering on validate and third-party codes collide under parallel writers (seen live)

    def __init__(self, creds: dict[str, Any], persist=None):
        super().__init__(creds)
        self.url = creds["url"].rstrip("/")
        self.base = self.url + "/api/index.php"
        self.h = {"DOLAPIKEY": creds["api_key"]}
        self._bank: int | None = None
        self._wh: int | None = None
        self._paytype: int | None = None

    # ---------------------------------------------------------------- helpers
    def call(self, method: str, path: str, params: dict | None = None, body: Any = None) -> Any:
        return http.request(method, self.base + path, headers=self.h, params=params, json_body=body)

    def list(self, path: str, sqlfilters: str | None = None, limit: int = 0, **params) -> list[dict]:
        out, page = [], 0
        while True:
            p = {"limit": 100, "page": page, **params}
            if sqlfilters:
                p["sqlfilters"] = sqlfilters
            try:
                rows = self.call("GET", path, p)
            except http.HttpError as e:
                if e.status == 404:  # Dolibarr answers 404 for "no rows"
                    return out
                raise
            rows = rows or []
            out += rows
            if len(rows) < 100 or (limit and len(out) >= limit):
                return out[:limit] if limit else out
            page += 1

    def link(self, kind: str, rid: Any) -> str:
        paths = {"thirdparty": "societe/card.php?socid=", "product": "product/card.php?id=", "invoice": "compta/facture/card.php?id=",
                 "supplierinvoice": "fourn/facture/card.php?id=", "payment": "compta/paiement/card.php?id="}
        return f"{self.url}/{paths.get(kind, '')}{rid}"

    def _ref(self, kind: str, rid: Any, label: str) -> ErpRef:
        return ErpRef("dolibarr", kind, str(rid), self.link(kind, rid), label)

    @staticmethod
    def _q(s: str) -> str:
        return s.replace("'", "\\'")

    def bank(self) -> int:
        if self._bank is None:
            rows = self.list("/bankaccounts", "(t.ref:=:'ZCASH')")
            if rows:
                self._bank = int(rows[0]["id"])
            else:
                self._bank = int(self.call("POST", "/bankaccounts", body={
                    "ref": "ZCASH", "label": "Cash (Zariya)", "type": 2, "currency_code": "PKR", "country_id": self._country_id(),
                    "date_solde": int(time.time()), "courant": 2, "clos": 0}))
        return self._bank

    def _country_id(self) -> int:
        try:
            rows = self.call("GET", "/setup/dictionary/countries", {"sqlfilters": "(t.code:=:'PK')", "limit": 1})
            return int(rows[0]["id"]) if rows else 1
        except http.HttpError:
            return 1

    def paytype(self) -> int:
        if self._paytype is None:
            rows = self.call("GET", "/setup/dictionary/payment_types", {"limit": 50}) or []
            cash = next((r for r in rows if r.get("code") == PAY_CASH), rows[0] if rows else {"id": 4})
            self._paytype = int(cash["id"])
        return self._paytype

    def warehouse(self) -> int:
        if self._wh is None:
            rows = self.list("/warehouses")
            self._wh = int(rows[0]["id"]) if rows else int(self.call("POST", "/warehouses", body={"label": "Main godown", "ref": "MAIN", "statut": 1}))
        return self._wh

    # ---------------------------------------------------------------- lifecycle
    def health(self) -> dict:
        s = self.call("GET", "/status")
        return {"ok": True, "version": (s.get("success") or {}).get("dolibarr_version"), "url": self.url}

    # ---------------------------------------------------------------- writes
    def _find_party(self, name: str) -> dict | None:
        rows = self.list("/thirdparties", f"(t.nom:=:'{self._q(name)}')", limit=1)
        return rows[0] if rows else None

    def upsert_party(self, p: Party) -> ErpRef:
        found = self._find_party(p.name)
        client = 1 if "customer" in p.roles else 0
        fourn = 1 if "supplier" in p.roles else 0
        if found:
            upd = {}
            if client and str(found.get("client")) in ("0", "None"):
                upd["client"] = 1
            if fourn and str(found.get("fournisseur")) in ("0", "None"):
                upd["fournisseur"] = 1
            if upd:
                self.call("PUT", f"/thirdparties/{found['id']}", body=upd)
            return self._ref("thirdparty", found["id"], p.name)
        body = {"name": p.name, "client": client, "fournisseur": fourn, "code_client": "-1" if client else None,
                "code_fournisseur": "-1" if fourn else None, "phone": p.phone or "", "town": p.city or "",
                "name_alias": ", ".join(p.aliases[:3])[:120], "note_private": note(p.provenance, p.id, p.aliases)}
        rid = self.call("POST", "/thirdparties", body={k: v for k, v in body.items() if v is not None})
        return self._ref("thirdparty", rid, p.name)

    def upsert_item(self, i: Item) -> ErpRef:
        rows = self.list("/products", f"(t.ref:=:'{self._q(i.id)}')", limit=1)
        if rows:
            return self._ref("product", rows[0]["id"], i.name)
        rid = self.call("POST", "/products", body={"ref": i.id, "label": i.name[:250], "type": 0, "status": 1, "status_buy": 1,
                                                   "price": i.sale_price or 0, "price_base_type": "HT", "cost_price": i.cost_price or 0,
                                                   "description": note(i.provenance, i.id, i.aliases)[:2000]})
        return self._ref("product", rid, i.name)

    def _lines(self, lines, items: dict[str, ErpRef]) -> list[dict]:
        return [{"fk_product": int(items[l.item_id].id), "qty": l.qty, "subprice": l.rate, "tva_tx": 0, "product_type": 0,
                 "desc": f"{l.qty:g} {l.uom}"} for l in lines]

    def _existing(self, path: str, field: str, ref: str) -> dict | None:
        rows = self.list(path, f"(t.{field}:=:'{self._q(ref)}')", limit=1)
        return rows[0] if rows else None

    def _invoice(self, ref: str, party: ErpRef, date: str, lines: list[dict], nt: str) -> tuple[int, bool]:
        """(invoice id, created now). An invoice that already exists is never paid again (idempotent re-runs)."""
        ex = self._existing("/invoices", "ref_client", ref)
        if ex:
            iid = int(ex["id"])
            if str(ex.get("statut", ex.get("status"))) == "0":  # left as draft by an interrupted run: no payment can exist yet
                self.call("POST", f"/invoices/{iid}/validate", body={"notrigger": 0})
                return iid, True
            return iid, False
        iid = int(self.call("POST", "/invoices", body={"socid": int(party.id), "type": 0, "date": _ts(date), "ref_client": ref,
                                                        "note_private": nt[:2000], "lines": lines}))
        self.call("POST", f"/invoices/{iid}/validate", body={"notrigger": 0})
        return iid, True

    def _pay_invoices(self, amounts: dict[int, float], date: str, ref: str) -> Any:
        return self.call("POST", "/invoices/paymentsdistributed", body={
            "arrayofamounts": {str(k): {"amount": round(v, 2), "multicurrency_amount": None} for k, v in amounts.items()},
            "datepaye": _ts(date), "paymentid": self.paytype(), "closepaidinvoices": "yes", "accountid": self.bank(),
            "num_payment": ref[:50], "comment": f"Zariya {ref}"})

    def create_sale(self, d: SalesDoc, party: ErpRef, items: dict[str, ErpRef], live: bool = False) -> ErpRef:
        iid, created = self._invoice(d.id, party, d.date, self._lines(d.lines, items), note(d.provenance, d.id))
        if d.paid and created:
            inv = self.call("GET", f"/invoices/{iid}")
            remain = float(inv.get("remaintopay") or (float(inv.get("total_ttc") or 0) - float(inv.get("totalpaid") or 0)))
            if remain > 0.01:
                self._pay_invoices({iid: min(d.paid, remain)}, d.date, f"{d.id}-PAY")
        return self._ref("invoice", iid, f"Invoice {d.total:g}")

    def create_purchase(self, d: PurchaseDoc, party: ErpRef, items: dict[str, ErpRef]) -> ErpRef:
        ex = self._existing("/supplierinvoices", "ref_supplier", d.id)
        if ex:
            return self._ref("supplierinvoice", ex["id"], f"Supplier invoice {d.total:g}")
        lines = [{"fk_product": int(items[l.item_id].id), "qty": l.qty, "subprice": l.rate, "tva_tx": 0, "product_type": 0,
                  "description": f"{l.qty:g} {l.uom}"} for l in d.lines]
        sid = int(self.call("POST", "/supplierinvoices", body={"socid": int(party.id), "ref_supplier": d.id, "date": _ts(d.date),
                                                                "note_private": note(d.provenance, d.id)[:2000], "lines": lines}))
        self.call("POST", f"/supplierinvoices/{sid}/validate", body={"notrigger": 0})
        if d.paid:
            self._pay_supplier(sid, d.paid, d.date, f"{d.id}-PAY")
        return self._ref("supplierinvoice", sid, f"Supplier invoice {d.total:g}")

    def _pay_supplier(self, sid: int, amount: float, date: str, ref: str) -> Any:
        return self.call("POST", f"/supplierinvoices/{sid}/payments", body={
            "datepaye": _ts(date), "payment_mode_id": self.paytype(), "closepaidinvoices": "yes", "accountid": self.bank(),
            "num_payment": ref[:50], "comment": f"Zariya {ref}", "amount": round(amount, 2)})

    def record_payment(self, p: Payment, party: ErpRef) -> ErpRef:
        """Spread the payment over the party's unpaid validated invoices, oldest first (FIFO, like the credit score)."""
        if p.direction == "in":
            open_inv = self.list("/invoices", f"(t.fk_soc:=:{int(party.id)}) and (t.paye:=:0) and (t.fk_statut:=:1)")
            open_inv.sort(key=lambda r: int(r.get("date") or 0))
            left, alloc = p.amount, {}
            for inv in open_inv:
                remain = float(inv.get("remaintopay") or (float(inv.get("total_ttc") or 0) - float(inv.get("totalpaid") or 0)))
                if remain <= 0.01:
                    continue
                take = min(left, remain)
                alloc[int(inv["id"])] = take
                left -= take
                if left <= 0.01:
                    break
            if not alloc:
                raise RuntimeError("Dolibarr: no unpaid invoice to apply this payment to (Dolibarr needs one)")
            r = self._pay_invoices(alloc, p.date, p.id)
            pid = r if isinstance(r, (int, str)) else next(iter(alloc))
            note_left = f" ({left:,.0f} unapplied: more than the open invoices)" if left > 0.01 else ""
            return self._ref("payment", pid, f"Payment {p.amount:g}{note_left}")
        open_bills = self.list("/supplierinvoices", f"(t.fk_soc:=:{int(party.id)}) and (t.paye:=:0) and (t.fk_statut:=:1)")
        open_bills.sort(key=lambda r: int(r.get("date") or 0))
        left, last = p.amount, None
        for b in open_bills:
            remain = float(b.get("remaintopay") or (float(b.get("total_ttc") or 0) - float(b.get("totalpaid") or 0)))
            if remain <= 0.01:
                continue
            take = min(left, remain)
            last = self._pay_supplier(int(b["id"]), take, p.date, p.id)
            left -= take
            if left <= 0.01:
                break
        if last is None:
            raise RuntimeError("Dolibarr: no unpaid supplier invoice to apply this payment to")
        return self._ref("payment", last if isinstance(last, (int, str)) else "", f"Supplier payment {p.amount:g}")

    def set_stock(self, s: StockLevel, item: ErpRef) -> ErpRef:
        prod = self.call("GET", f"/products/{int(item.id)}", {"includestockdata": 1})
        cur = float(prod.get("stock_reel") or 0)
        delta = round(s.qty - cur, 4)
        if abs(delta) < 1e-6:
            return self._ref("product", item.id, f"Stock already {s.qty:g}")
        mid = self.call("POST", "/stockmovements", body={"product_id": int(item.id), "warehouse_id": self.warehouse(), "qty": delta,
                                                          "movementlabel": "Stock count (Zariya)", "movementcode": "ZARIYA"})
        return self._ref("product", item.id, f"Stock {s.qty:g} (movement {mid})")

    def set_opening(self, o: OpeningBalance, party: ErpRef) -> ErpRef:
        ref = f"OPEN-{o.party_id}"
        iid, _ = self._invoice(ref, party, o.date, [{"desc": "Opening balance (khata) migrated by Zariya AI", "qty": 1, "subprice": o.amount,
                                                  "tva_tx": 0, "product_type": 1}], note(o.provenance, o.party_id))
        return self._ref("invoice", iid, f"Opening balance {o.amount:g}")

    # ---------------------------------------------------------------- reads
    def _names(self) -> dict[str, str]:
        return {str(t["id"]): t["name"] for t in self.list("/thirdparties")}

    def receivables(self) -> list[dict]:
        names = self._names()
        bal: dict[str, float] = {}
        for inv in self.list("/invoices", "(t.paye:=:0) and (t.fk_statut:=:1)"):
            remain = float(inv.get("remaintopay") or (float(inv.get("total_ttc") or 0) - float(inv.get("totalpaid") or 0)))
            sid = str(inv.get("socid"))
            bal[sid] = bal.get(sid, 0) + remain
        return sorted([{"party": names.get(k, k), "amount": round(v, 2), "ref_url": self.link("thirdparty", k)} for k, v in bal.items() if v > 0.005],
                      key=lambda x: -x["amount"])

    def sales_lines(self) -> list[dict]:
        names = self._names()
        out = []
        for inv in self.list("/invoices", "(t.fk_statut:>:0)"):
            for l in inv.get("lines") or []:
                out.append({"date": _date(inv.get("date")), "party": names.get(str(inv.get("socid")), ""), "item": l.get("product_label") or l.get("desc") or "",
                            "qty": float(l.get("qty") or 0), "amount": float(l.get("total_ht") or 0), "doc": inv.get("ref"),
                            "ref_url": self.link("invoice", inv["id"])})
        return out

    def stock_levels(self) -> list[dict]:
        return [{"item": p["label"], "qty": float(p.get("stock_reel") or 0), "uom": "pcs", "ref_url": self.link("product", p["id"])}
                for p in self.list("/products", includestockdata=1)]

    def parties(self) -> list[dict]:
        return [{"name": t["name"], "ref": "", "phone": t.get("phone") or "", "city": t.get("town") or "",
                 "roles": (["customer"] if str(t.get("client")) in ("1", "3") else []) + (["supplier"] if str(t.get("fournisseur")) == "1" else [])}
                for t in self.list("/thirdparties")]

    def items(self) -> list[dict]:
        return [{"name": p["label"], "ref": p["ref"], "uom": "pcs", "sale_price": float(p.get("price") or 0), "cost_price": float(p.get("cost_price") or 0)}
                for p in self.list("/products")]
