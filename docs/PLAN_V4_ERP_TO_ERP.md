# Plan v4 — Zariya Switch: ERP-to-ERP migration + integration (PLANNED, NOT BUILT)

Status: **added to the plan on 2026-12-11 at Yaseen's request. Do not start until Yaseen has tested the current app and says "proceed".**

## The idea
A business already on one ERP (e.g. Tally, QuickBooks, Odoo) wants to move to another (e.g. SAP Business One, Dynamics 365 BC).
Today that is a consultant project of weeks: export spreadsheets, map fields by hand, re-key, reconcile.
Zariya Switch does it agentically: **read the source ERP → canonical model → clean + map → plan → owner approves → write to the target ERP → prove that the books match.**
Plus **integration**: keep two ERPs in sync during the move (dual-run), or permanently (e.g. Tally for accounts + Odoo for stock).

## What already exists (the base)
- Canonical model with provenance; 12 adapters behind one interface; capability matrix.
- `export_dataset()` on the base adapter + "ERP badlo" job: master data + opening udhaar + stock from a connected ERP into the plan/approve flow.
- Batched, resumable, idempotent writes (Step Functions chunks); link map stamped with the ERP instance.
- Drift check (ERP vs what Zariya wrote) — the start of a "books match" proof.

## What v4 adds
1. **Full readers for every ERP** (today readers cover master data + balances + stock):
   open invoices/bills with lines, payments and allocations, credit notes, chart of accounts, tax codes, price lists,
   warehouses, UOMs, and (optional) closed history for N years.
2. **Mapping agent per pair** (ERP Skill Packs both sides): chart of accounts mapping, tax mapping (incl. FBR/GST),
   UOM and item-variant mapping, custom fields. The LLM proposes mappings; every mapping is shown with examples and
   the owner/consultant approves. Numbers are never produced by the LLM.
3. **Cut-over strategies** the owner chooses: (a) balances-only (master + opening balances + open documents — default),
   (b) full history, (c) phased by module (customers first, then stock, then accounts).
4. **Proof that the books match**: trial balance, AR/AP ageing, stock valuation and per-party balances compared
   source vs target, with a signed "Switch report" (each difference explained or flagged).
5. **Integration / dual-run mode**: during the move, new entries in the source ERP flow to the target (change feed by
   polling `write_date`/webhooks); conflicts go to the existing review queue. Also usable permanently between two ERPs.
6. **Rollback**: everything Zariya creates in the target is tagged; a dry-run and an "undo this switch" plan
   (deleting ERP data still needs explicit owner approval).
7. **Scale**: 5,000+ parties, 100k+ documents — chunked Step Functions map, per-ERP rate limits, resumable.

## Order of work (when approved)
| Step | Deliverable | Pair used to prove it |
|---|---|---|
| 1 | Readers: open invoices + payments for Odoo, ERPNext, Dolibarr | live, self-hosted |
| 2 | Switch job type + mapping review screen API | Odoo → ERPNext |
| 3 | Books-match report (TB, AR ageing, stock value) | Odoo → ERPNext, ERPNext → Dolibarr |
| 4 | Dual-run sync (change feed + conflicts) | Odoo ⇄ ERPNext |
| 5 | SaaS readers (QuickBooks, Xero, Zoho, Tally) once accounts exist | sandbox |
| 6 | Target writers for SAP B1 / NetSuite / Dynamics BC | needs partner sandboxes |

## Honest limits (to state in the pitch)
- SAP Business One and NetSuite need partner/sandbox access we do not have yet; the adapters exist but are untested.
- Full-history migration of years of accounting entries is slow on some SaaS APIs (rate limits); balances-only is the default.
- Payroll/HR and manufacturing BOMs are out of scope for v4.
