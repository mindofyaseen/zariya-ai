# Zariya AI: PROGRESS

_Last update: 2026-12-11 (PKT). Deadline: Sat 12 Dec, 09:00 PKT (target 08:30)._

## ⏳ Waiting for Yaseen
1. **Submit the Anthropic use-case form** (Bedrock console → Model access → Anthropic). Until then the app runs on Amazon Nova. After approval it switches to Claude automatically, with no deploy needed.
2. **SaaS ERP credentials (optional):** put the JSON in Secrets Manager. See `docs/ERP_CREDENTIALS.md`.
3. **Submission form:** team/member names, demo video link (record it using `docs/demo-script.md`).

## ✅ Done
- Phase 0: repo, CLAUDE.md (Zariya AI), AGENTS.md, CONTEXT.md, PRD.
- Phase 1: Terraform infra on AWS us-east-1 (network, KMS, S3, DynamoDB, Secrets, CloudTrail, EC2 with Odoo 18 + ERPNext v16, Bedrock Guardrails).
- Phase 2: canonical model, cleaning (numbers, units, phones, dates, party merge), parsers (Excel, WhatsApp, parchi photo), fictional Al-Noor Traders sample data, health score.
- Phase 3: migration engine: plan → approval (Step Functions task token + plan hash) → Odoo + ERPNext → X-ray with citations.
- Phase 4: Daily Sync: message/photo → draft → approve → ERP; shadow mode + trust score.
- Phase 5: Ask: Roman Urdu Q&A, numbers from code, chart, citations, guardrails.
- Phase 6: 7 SaaS connectors (Zoho, QuickBooks, Xero, Salesforce, SAP B1, NetSuite, Dynamics BC). Built from docs, not live-tested.
- Phase 7: web app on CloudFront with the logo theme (navy + green), observability, Well-Architected review, 24 tests.
- Phase 8: README, demo script, judge Q&A, QR code (`docs/qr-app.png`).

## Links
- App: https://d226znrby6i946.cloudfront.net (key: `terraform output -raw demo_key` in `infra/terraform/envs/hackathon`)
- Odoo: https://odoo-18-206-33-15.sslip.io · ERPNext: https://erpnext-18-206-33-15.sslip.io
- Repo: https://github.com/mindofyaseen/zariya-ai

## Known limits
Nova instead of Claude (form pending) · WhatsApp-style chat, not a real number · SaaS connectors not live-tested · one EC2 for both demo ERPs.

## After the hackathon
Stop the ERP EC2 instance (`t3.xlarge`) when it is not needed, to save cost.

## Last verification (cloud, 2026-12-11)
Fresh ERPs → sample migration: health 51 → 94; plan-hash tamper returns 403; **Odoo 42 ok / 0 errors, ERPNext 42 ok / 0 errors**; receivables identical in both (Rs 383,680, 5 customers); Ask ~1 s; off-topic refused; Sync "2000 cash mila" counted once.
