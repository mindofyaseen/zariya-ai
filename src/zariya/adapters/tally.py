"""Tally Prime adapter (XML over HTTP; TallyPrime acts as an HTTP server, default port 9000).
Tier: connector. Built from Tally's integration docs; NOT yet run against a live TallyPrime.

Tally runs on the owner's Windows PC, so the cloud reaches it through a tunnel URL the owner sets up
(creds: url, company). Mapping: Party -> LEDGER under Sundry Debtors/Creditors, Item -> STOCKITEM,
SalesDoc -> Sales voucher (item invoice), PurchaseDoc -> Purchase voucher, Payment -> Receipt/Payment voucher,
OpeningBalance -> ledger OPENINGBALANCE. The canonical id goes into the voucher REFERENCE / NARRATION.
Reads use a TDL collection of Sundry Debtors with their closing balances (debit balances come back negative)."""
from __future__ import annotations

import re
from typing import Any
from xml.sax.saxutils import escape

from ..canonical import Item, OpeningBalance, Party, Payment, PurchaseDoc, SalesDoc
from . import http
from .base import ERPAdapter, ErpRef, SkillPack

SKILL = SkillPack(
    erp="tally", display_name="Tally Prime", tier="connector",
    api="XML over HTTP (TallyPrime as server, port 9000), Import Data / Export Collection",
    auth="no login on the XML port: reachable only through the owner's tunnel URL (keep it private); company name",
    mapping={"Party": "LEDGER (Sundry Debtors / Sundry Creditors)", "Item": "STOCKITEM (base unit)",
             "SalesDoc": "VOUCHER Sales (Invoice view, inventory entries)", "PurchaseDoc": "VOUCHER Purchase",
             "Payment": "VOUCHER Receipt / Payment (Cash)", "OpeningBalance": "LEDGER OPENINGBALANCE"},
    required_fields={"LEDGER": ["NAME", "PARENT"], "VOUCHER": ["DATE", "VOUCHERTYPENAME", "PARTYLEDGERNAME", "LEDGERENTRIES.LIST"]},
    quirks=["Amounts: debit side is negative in XML (ISDEEMEDPOSITIVE=Yes, AMOUNT=-x)", "Dates are YYYYMMDD",
            "A company must be open in TallyPrime", "Educational mode limits voucher dates",
            "Ledgers 'Sales', 'Purchase' and 'Cash' must exist (Tally creates Cash by default)"],
    docs=["https://help.tallysolutions.com/xml-integration/", "https://help.tallysolutions.com/tallyprime-as-server/"],
    status_note="Built from Tally's XML integration docs; not yet run against a live TallyPrime (needs the owner's PC + tunnel).")


def _d(iso: str) -> str:
    return iso.replace("-", "")[:8]


def _amt(x: float) -> str:
    return f"{x:.2f}"


class TallyAdapter(ERPAdapter):
    key, skill = "tally", SKILL

    def __init__(self, creds: dict[str, Any], persist=None):
        super().__init__(creds)
        self.url = creds["url"].rstrip("/")
        self.company = creds.get("company", "")

    # ---------------------------------------------------------------- XML plumbing
    def _post(self, xml: str) -> str:
        r = http.request("POST", self.url, headers={"Content-Type": "text/xml;charset=utf-8", "Accept": "text/xml"},
                         data=xml.encode("utf-8"), timeout=60)
        return r if isinstance(r, str) else str(r)

    def import_xml(self, report: str, messages: str) -> dict:
        xml = (f"<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC>"
               f"<REPORTNAME>{report}</REPORTNAME><STATICVARIABLES><SVCURRENTCOMPANY>{escape(self.company)}</SVCURRENTCOMPANY>"
               f"</STATICVARIABLES></REQUESTDESC><REQUESTDATA><TALLYMESSAGE xmlns:UDF=\"TallyUDF\">{messages}</TALLYMESSAGE>"
               f"</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>")
        return parse_response(self._post(xml))

    # ---------------------------------------------------------------- builders (pure: unit-tested)
    @staticmethod
    def ledger_xml(name: str, parent: str, opening: float | None = None, note: str = "") -> str:
        ob = f"<OPENINGBALANCE>{_amt(-opening)}</OPENINGBALANCE>" if opening else ""
        return (f"<LEDGER NAME=\"{escape(name)}\" ACTION=\"Create\"><NAME.LIST><NAME>{escape(name)}</NAME></NAME.LIST>"
                f"<PARENT>{parent}</PARENT><ISBILLWISEON>Yes</ISBILLWISEON>{ob}<DESCRIPTION>{escape(note[:200])}</DESCRIPTION></LEDGER>")

    @staticmethod
    def stockitem_xml(name: str, unit: str, rate: float | None) -> str:
        return (f"<UNIT NAME=\"{escape(unit)}\" ACTION=\"Create\"><NAME>{escape(unit)}</NAME><ISSIMPLEUNIT>Yes</ISSIMPLEUNIT></UNIT>"
                f"<STOCKITEM NAME=\"{escape(name)}\" ACTION=\"Create\"><NAME.LIST><NAME>{escape(name)}</NAME></NAME.LIST>"
                f"<BASEUNITS>{escape(unit)}</BASEUNITS>{f'<STANDARDPRICELIST.LIST><RATE>{_amt(rate)}/{escape(unit)}</RATE></STANDARDPRICELIST.LIST>' if rate else ''}"
                f"</STOCKITEM>")

    @staticmethod
    def invoice_xml(vtype: str, ref: str, date: str, party: str, lines: list[tuple[str, float, str, float]], narration: str) -> str:
        """vtype Sales|Purchase. lines: (item, qty, unit, rate). Sales: party debit (negative), Sales ledger credit."""
        sales = vtype == "Sales"
        total = round(sum(q * r for _, q, _, r in lines), 2)
        inv = "".join(
            f"<ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>{escape(i)}</STOCKITEMNAME><ISDEEMEDPOSITIVE>{'No' if sales else 'Yes'}</ISDEEMEDPOSITIVE>"
            f"<RATE>{_amt(r)}/{escape(u)}</RATE><AMOUNT>{_amt(q * r if sales else -q * r)}</AMOUNT>"
            f"<ACTUALQTY>{q:g} {escape(u)}</ACTUALQTY><BILLEDQTY>{q:g} {escape(u)}</BILLEDQTY>"
            f"<ACCOUNTINGALLOCATIONS.LIST><LEDGERNAME>{vtype}</LEDGERNAME><ISDEEMEDPOSITIVE>{'No' if sales else 'Yes'}</ISDEEMEDPOSITIVE>"
            f"<AMOUNT>{_amt(q * r if sales else -q * r)}</AMOUNT></ACCOUNTINGALLOCATIONS.LIST></ALLINVENTORYENTRIES.LIST>"
            for i, q, u, r in lines)
        party_amt = -total if sales else total
        return (f"<VOUCHER VCHTYPE=\"{vtype}\" ACTION=\"Create\" OBJVIEW=\"Invoice Voucher View\"><DATE>{_d(date)}</DATE>"
                f"<VOUCHERTYPENAME>{vtype}</VOUCHERTYPENAME><REFERENCE>{escape(ref)}</REFERENCE><PARTYLEDGERNAME>{escape(party)}</PARTYLEDGERNAME>"
                f"<PERSISTEDVIEW>Invoice Voucher View</PERSISTEDVIEW><ISINVOICE>Yes</ISINVOICE><NARRATION>{escape(narration[:400])}</NARRATION>"
                f"<LEDGERENTRIES.LIST><LEDGERNAME>{escape(party)}</LEDGERNAME><ISDEEMEDPOSITIVE>{'Yes' if sales else 'No'}</ISDEEMEDPOSITIVE>"
                f"<ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>{_amt(party_amt)}</AMOUNT></LEDGERENTRIES.LIST>{inv}</VOUCHER>")

    @staticmethod
    def receipt_xml(ref: str, date: str, party: str, amount: float, incoming: bool) -> str:
        vt = "Receipt" if incoming else "Payment"
        party_amt, cash_amt = (amount, -amount) if incoming else (-amount, amount)
        return (f"<VOUCHER VCHTYPE=\"{vt}\" ACTION=\"Create\"><DATE>{_d(date)}</DATE><VOUCHERTYPENAME>{vt}</VOUCHERTYPENAME>"
                f"<REFERENCE>{escape(ref)}</REFERENCE><NARRATION>Zariya {escape(ref)}</NARRATION>"
                f"<LEDGERENTRIES.LIST><LEDGERNAME>{escape(party)}</LEDGERNAME><ISDEEMEDPOSITIVE>{'No' if incoming else 'Yes'}</ISDEEMEDPOSITIVE>"
                f"<AMOUNT>{_amt(party_amt)}</AMOUNT></LEDGERENTRIES.LIST>"
                f"<LEDGERENTRIES.LIST><LEDGERNAME>Cash</LEDGERNAME><ISDEEMEDPOSITIVE>{'Yes' if incoming else 'No'}</ISDEEMEDPOSITIVE>"
                f"<AMOUNT>{_amt(cash_amt)}</AMOUNT></LEDGERENTRIES.LIST></VOUCHER>")

    # ---------------------------------------------------------------- adapter
    def health(self) -> dict:
        txt = self._post("<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>"
                         "<ID>List of Companies</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
                         "</STATICVARIABLES></DESC></BODY></ENVELOPE>")
        return {"ok": "<ENVELOPE" in txt.upper(), "companies": re.findall(r"<NAME[^>]*>([^<]+)</NAME>", txt)[:10]}

    def _ok(self, r: dict, what: str) -> None:
        if r["errors"] and "already exists" not in r["text"].lower():
            raise RuntimeError(f"Tally rejected {what}: {r['text'][:300]}")

    def upsert_party(self, p: Party) -> ErpRef:
        parent = "Sundry Creditors" if p.roles == ["supplier"] else "Sundry Debtors"
        self._ok(self.import_xml("All Masters", self.ledger_xml(p.name, parent, note=f"Zariya {p.id}")), f"ledger {p.name}")
        return ErpRef("tally", "LEDGER", p.name, "", p.name)

    def upsert_item(self, i: Item) -> ErpRef:
        unit = {"pcs": "Nos", "carton": "Ctn", "dozen": "Dzn", "litre": "Ltr"}.get(i.uom, i.uom)
        self._ok(self.import_xml("All Masters", self.stockitem_xml(i.name, unit, i.sale_price)), f"stock item {i.name}")
        return ErpRef("tally", "STOCKITEM", i.name, "", i.name)

    def _units(self, lines, items) -> list[tuple[str, float, str, float]]:
        u = {"pcs": "Nos", "carton": "Ctn", "dozen": "Dzn", "litre": "Ltr"}
        return [(items[l.item_id].id, l.qty, u.get(l.uom, l.uom), l.rate) for l in lines]

    def create_sale(self, d: SalesDoc, party, items, live=False) -> ErpRef:
        r = self.import_xml("Vouchers", self.invoice_xml("Sales", d.id, d.date, party.id, self._units(d.lines, items), f"Zariya {d.id}"))
        self._ok(r, f"sales voucher {d.id}")
        if d.paid:
            self._ok(self.import_xml("Vouchers", self.receipt_xml(f"{d.id}-PAY", d.date, party.id, d.paid, True)), "receipt")
        return ErpRef("tally", "VOUCHER", r.get("last_id") or d.id, "", f"Sales {d.total:g}")

    def create_purchase(self, d: PurchaseDoc, party, items) -> ErpRef:
        r = self.import_xml("Vouchers", self.invoice_xml("Purchase", d.id, d.date, party.id, self._units(d.lines, items), f"Zariya {d.id}"))
        self._ok(r, f"purchase voucher {d.id}")
        return ErpRef("tally", "VOUCHER", r.get("last_id") or d.id, "", f"Purchase {d.total:g}")

    def record_payment(self, p: Payment, party) -> ErpRef:
        r = self.import_xml("Vouchers", self.receipt_xml(p.id, p.date, party.id, p.amount, p.direction == "in"))
        self._ok(r, f"payment {p.id}")
        return ErpRef("tally", "VOUCHER", r.get("last_id") or p.id, "", f"Payment {p.amount:g}")

    def set_opening(self, o: OpeningBalance, party) -> ErpRef:
        xml = (f"<LEDGER NAME=\"{escape(party.id)}\" ACTION=\"Alter\"><NAME.LIST><NAME>{escape(party.id)}</NAME></NAME.LIST>"
               f"<OPENINGBALANCE>{_amt(-o.amount)}</OPENINGBALANCE></LEDGER>")
        self._ok(self.import_xml("All Masters", xml), f"opening {party.id}")
        return ErpRef("tally", "LEDGER", party.id, "", f"Opening {o.amount:g}")

    def receivables(self) -> list[dict]:
        txt = self._post("<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>"
                         "<ID>ZariyaDebtors</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
                         f"<SVCURRENTCOMPANY>{escape(self.company)}</SVCURRENTCOMPANY></STATICVARIABLES><TDL><TDLMESSAGE>"
                         "<COLLECTION NAME=\"ZariyaDebtors\" ISMODIFY=\"No\"><TYPE>Ledger</TYPE><CHILDOF>$$GroupSundryDebtors</CHILDOF>"
                         "<BELONGSTO>Yes</BELONGSTO><FETCH>Name, ClosingBalance</FETCH></COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>")
        return parse_debtors(txt)


def parse_response(txt: str) -> dict:
    def n(tag: str) -> int:
        m = re.search(rf"<{tag}>\s*(-?\d+)\s*</{tag}>", txt or "")
        return int(m.group(1)) if m else 0
    last = re.search(r"<LASTVCHID>\s*(\d+)\s*</LASTVCHID>", txt or "")
    errs = n("ERRORS") + (1 if "<LINEERROR>" in (txt or "") else 0)
    return {"created": n("CREATED"), "altered": n("ALTERED"), "errors": errs, "last_id": last.group(1) if last else None, "text": txt or ""}


def parse_debtors(txt: str) -> list[dict]:
    out = []
    for block in re.findall(r"<LEDGER\b[^>]*>(.*?)</LEDGER>", txt or "", re.S):
        name = re.search(r"<NAME[^>]*>([^<]+)</NAME>", block)
        cb = re.search(r"<CLOSINGBALANCE[^>]*>\s*(-?[\d.,]+)\s*</CLOSINGBALANCE>", block)
        if name and cb:
            amt = -float(cb.group(1).replace(",", ""))  # debit (owed to us) is negative in Tally XML
            if amt > 0.005:
                out.append({"party": name.group(1).strip(), "amount": round(amt, 2), "ref_url": ""})
    m = re.findall(r"<LEDGER NAME=\"([^\"]+)\"[^>]*>.*?<CLOSINGBALANCE[^>]*>\s*(-?[\d.,]+)", txt or "", re.S)
    if not out and m:
        out = [{"party": n, "amount": round(-float(v.replace(",", "")), 2), "ref_url": ""} for n, v in m if -float(v.replace(",", "")) > 0.005]
    return sorted(out, key=lambda x: -x["amount"])
