# PRD: Zariya AI v1 (hackathon MVP)

## Problem
Pakistani SMB wholesalers and retailers keep their books in WhatsApp groups, Excel files and parchi books. ERP adoption fails at data entry, both during migration and every day after it. Without a fix, owners decide from memory, udhaar leaks, and ERP licences that were bought go unused.

## Goals
1. A messy real-world book (Excel + chat + parchis) is migrated into an ERP in **under 2 minutes, with 0 hand-typed records**.
2. **100% of ERP writes are human-approved** and traceable to a source line, cell or photo line.
3. Daily entries are drafted from a WhatsApp-style message with **≥90% accepted unchanged** (shadow-mode trust score).
4. The owner gets Roman Urdu answers whose **numbers are computed from the ERP**, and none are invented by the model.
5. The same data lands natively in **≥2 different ERPs**.

## Non-goals (v1)
- Real WhatsApp Business number (needs Meta verification). Roadmap.
- Urdu voice. Transcribe does not support Urdu yet.
- Self-serve sign-up and billing. Demo keys per tenant.
- Live-tested SaaS connectors without credentials. Shipped as connectors and labelled honestly.
- Custom ERP generation ("Apna ERP bolo"). Stretch.

## Users
- **Owner (Seth):** approves, asks questions, trusts numbers only with proof.
- **Munshi / staff:** sends messages and photos and never opens the ERP.
- **ERP reseller (channel):** needs fast, clean migrations to close deals.

## Requirements
| P | Requirement | Acceptance |
|---|---|---|
| P0 | Ingest xlsx/csv, a WhatsApp export and photos | All 5 sample files are parsed; bad file types are rejected (400) |
| P0 | Cleaning with an X-ray | Every fix has before/after, a reason and a source citation; the health score is shown before and after |
| P0 | Approval-gated migration | Writes only after approval; a plan-hash mismatch returns 403; reject is audited |
| P0 | Odoo + ERPNext deep adapters | Parties, items, stock, opening balances, invoices/bills and payments are created idempotently |
| P0 | Daily sync with shadow mode | Message → draft → approve → ERP record; the trust score updates; money entries are flagged |
| P0 | Ask in Roman Urdu | Top udhaar, party balance, sales, stock; numbers computed in code; off-topic and injection are refused |
| P1 | Parchi photo in Sync | A photo becomes a draft sale or purchase |
| P1 | 7 SaaS connectors | Registered, with documented credentials and unit-tested auth |
| P2 | Real WhatsApp, voice, forecasting, FBR e-invoicing, Skill Pack marketplace | The design keeps channels, ERPs and agents pluggable |

## Success metrics
- Leading: time to migrate, % of fixes accepted, trust score, Ask latency (< 3 s).
- Lagging: ERP still in use after 30 days, entries per week by staff, conversion rate for resellers.

## Open questions
- Pricing in PKR per location (owner/business).
- Which SaaS ERP first in Pakistan: Zoho Books vs QuickBooks (market research).
- WhatsApp BSP vs AWS End User Messaging Social (engineering + cost).
