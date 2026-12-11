# Zariya AI: PROGRESS

_Last update: 2026-12-11 ~18:25 PKT. Deadline: Sat 12 Dec, 09:00 PKT (target 08:30)._

## ⏳ Waiting for Yaseen
1. **Submit the Anthropic use-case form** (Bedrock console → Model access → Anthropic). Until then the app runs on Amazon Nova; after approval it switches to Claude with no deploy.
2. **Old CloudFront URL** (d226znrby6i946.cloudfront.net): keep it as a fallback, or remove it? (Recommendation: keep until after judging.)
3. **Old Amplify Gen 3 app "unseen"** (7 Dec, earlier project): leave it, or delete? Not touched.
4. **Submission form:** team/member names, demo video link (record with `docs/demo-script.md`).
5. Later: real WhatsApp (deferred by you).

## ✅ Done
- Phases 0–8 (first scope): infra, parsers, migration to Odoo + ERPNext with approval, Daily Sync, Ask, 7 SaaS connectors (not live-tested), UI, docs.
- **Scope v2:**
  - Scale sample sets: small, 500 and 5,000 fictional customers (clients sheet, orders sheet, one WhatsApp chat per customer, answer key).
  - Rules-first ingest (500 set: 2,939 of 2,992 messages by rules, 53 by AI), entity resolution with blocking, cut-over migration, batched resumable ERP writes (Step Functions chunk loop), summary approval.
  - Leakage Finder, Galti Pakar, payments not in books, credit score A–D with reasons.
  - Udhaar Recovery Agent: drafts → owner approves each → in-app WhatsApp outbox (simulated) → promise tracked → follow-up.
  - Subah ki report: 08:00 PKT EventBridge Scheduler + preview button.
  - "Demo shuru karein" judge button: signed 2-hour session, rate limited, daily reset 04:00 PKT.
  - **Amplify Hosting:** https://main.dmu9vgoho7rgs.amplifyapp.com (`/api/*` proxied to API Gateway). New QR code: `docs/qr-app.png`.
  - Tests: 38 passing.

## Links
- **App:** https://main.dmu9vgoho7rgs.amplifyapp.com (fallback: https://d226znrby6i946.cloudfront.net)
- Odoo: https://odoo-18-206-33-15.sslip.io · ERPNext: https://erpnext-18-206-33-15.sslip.io
- Repo: https://github.com/mindofyaseen/zariya-ai

## Known limits
Nova instead of Claude (form pending) · WhatsApp is simulated in-app · SaaS connectors not live-tested · one EC2 for both demo ERPs · a few look-alike names stay unmerged at 5,000 customers (on purpose).

## After the hackathon
Stop the ERP EC2 instance (`t3.xlarge`) when not needed.

## Last verification (cloud via Amplify, 500-customer set, 2026-12-11 ~18:20 PKT)
Judge session → parse 42 s (2,939 messages by rules, 53 by AI) → plan 1,697 ops, health 70 → 99 → approve → chunked writes: **Odoo 1,689 ok / 0 errors; ERPNext 1,600 ok / 3 errors** (UOM race between writer threads; fixed and deployed) → findings: 84 leakage (Rs 969,750), 67 mismatches, 131 payments not in books → 25 reminder drafts → morning report built. Total ~6 min.
