# Zariya AI — Master Prompt & Project Constitution

> This file is the single source of truth for every AI agent working in this repo (Claude Code or any other agent).
> Read it fully before doing anything. Re-read the "Working Protocol" section at the start of every phase.
> Repo: https://github.com/mindofyaseen/zariya-ai

> **Rebrand note (2026-12-11):** the product was renamed from UNSEEN to **Zariya AI**; the repo is now `mindofyaseen/zariya-ai`.
> AWS resource names keep the original `unseen` prefix (Terraform state bucket, table, buckets, roles) because they were
> already provisioned; renaming them would mean destroy/recreate for no user benefit. See `docs/CONTEXT.md`.

---

## 0. Who you are working with
- **Human supervisor:** Yaseen (product owner). He makes the decisions. You propose, he approves.
- **Language:** he is comfortable in Roman Urdu and English. Ask questions in simple English or Roman Urdu.
- **Mindset:** this is NOT a throwaway hackathon project. It is the first version of a company. Design every part so it can expand (more ERPs, more channels, more AI features, more tenants). But ship what is needed for the hackathon first.

---

## 1. Hackathon context (hard constraints)
- Event: **AWSome Build Hackathon 1.0**, AWS Student Builder Group, GIKI. Theme: **"Karobar, Redefined"** — technology that takes real work off Pakistani SMB owners who run their business over WhatsApp, Excel and memory.
- **Submission deadline: Saturday 12 Dec 2026, 09:00 PKT sharp** (target 08:30). Submit: team/member names + track(s), GitHub repo link the judges can open, a public demo video link, a short description (who it's for, the problem, what it does).
- **Presentation:** 3 minutes live + 3–4 minutes Q&A. Judges may give their own random input — the demo must work end-to-end on realistic, unscripted inputs.
- **Rules:**
  1. Use at least one AWS service for a real purpose.
  2. Build during the hackathon. **This repo name was used for an earlier project.** If any earlier code exists in the repo, do NOT build on it silently: ask Yaseen whether to start a fresh branch/folder, and disclose any reused code in the README.
  3. A human must approve anything risky (spending money, messaging a customer/supplier, deleting or overwriting ERP data, rejecting a job applicant).
  4. Only made-up or anonymised data, clearly labelled. No real people's personal information.
- **Judging weights:** problem & impact backed by research 20% · smart original solution fitting WhatsApp/Urdu/low cost 20% · **working live demo 25%** · build quality + human approval + labelled data 10% · presentation & Q&A 15% · AWS use 10%.
- **Tracks targeted:** Orders & Operations (primary), Growth (analytics), People & Teams (staff send entries via WhatsApp).

---

## 2. The product

### One-liner
**Zariya AI is a B2B agentic AI platform that moves Pakistani SMBs from WhatsApp and Excel into real ERPs — and then keeps their ERP updated from WhatsApp, so nobody ever does data entry again.**

*(Name meaning for the pitch: **zariya** (ذریعہ) means "the means / the channel" in Urdu: the channel through which a shop's business data flows from WhatsApp, Excel and parchis into a real ERP.)*

### The problem
- Pakistani SMBs run on WhatsApp, Excel and memory. ERPs exist, but adoption fails because **someone has to type everything in** — first during migration, then every single day.
- Owners lose time, data is scattered, and decisions are made from memory.
- Existing ERP vendors assume clean data and trained staff. Migration consultants are expensive and slow.

### What Zariya AI does (four capabilities)
1. **Migrate** — take messy WhatsApp chat exports, Excel/CSV/Google-Sheets files and photos of bills/khata pages, clean them (duplicates, spelling variants, units, missing fields), and load them into the customer's chosen ERP.
2. **Sync daily** — staff keep working the way they already do: a WhatsApp message, a photo of a parchi/bill, or a voice note becomes the correct ERP record (sale, purchase, stock move, receivable).
3. **Ask** — the owner asks questions in Roman Urdu/Urdu/English ("sab se zyada udhaar kis pe hai?") and gets answers from the ERP data, with charts and citations.
4. **Custom ERP (roadmap / stretch)** — the owner describes the business in plain language and Zariya AI configures a tailored ERP (custom fields, workflows) on a supported open-source ERP.

### ERP-specialist strategy (not generic)
Each ERP gets a dedicated **ERP Skill Pack** + **ERP Specialist Agent** that understands that ERP's data model, required fields, workflows, quirks and API — not a generic CSV dump.

| Tier | ERP | Hackathon depth |
|---|---|---|
| 🟢 Deep, live demo | **Odoo** (Community, self-hosted) | Migration + daily sync + Q&A, fully live |
| 🟢 Deep, live demo | **ERPNext** (Frappe, self-hosted) | Migration + daily sync, live |
| 🟡 Medium | **Zoho Books** | Migration working (if developer access is obtained quickly) |
| 🟡 Medium | **QuickBooks Online** (sandbox) | Customers/items/invoices migration (if sandbox access is quick) |
| 🔵 Connector ready | **Xero**, **Salesforce** (Developer Edition) | Mapping + one basic write |
| 🔵 Roadmap | SAP Business One, Oracle NetSuite, Microsoft Dynamics 365 BC | Architecture only |

Rules for tiers:
- **Verify access first.** For any SaaS ERP, check in Phase 1 how long developer/sandbox signup takes. If not usable within ~30 minutes, move it down a tier and tell Yaseen.
- Never claim in docs or UI that an ERP is supported deeper than it really is.

### Hero demo moment
A judge edits a messy Excel / chat (adds typos, duplicates, missing values) → Zariya AI migrates the **same data into Odoo and ERPNext side by side**, each in its own native structure, with a "what I cleaned" report → the judge sends a WhatsApp-style message or photographs a handwritten parchi → both ERPs update → the owner asks a Roman Urdu question and gets a cited answer.

### Twists (product differentiators) — implement in this priority
1. **Live migration X-ray:** show exactly what was cleaned and why ("Rashid bhai" + "Rasheed" merged, "4.5k" → 4500, "do carton" → 2 cartons).
2. **WhatsApp IS the ERP front-end:** staff never open the ERP; entries go in via message/photo/voice, reports come back the same way.
3. **Shadow mode + trust score:** in the first days, the agent only proposes entries; the owner approves; Zariya AI shows its measured accuracy ("94% of proposed entries accepted unchanged").
4. **Proof for every number:** every ERP record created by Zariya AI links back to its source (chat line, Excel cell, photo region).
5. **Data health score:** before/after quality score of the business data (duplicates, missing fields, inconsistent units).
6. **One data, many ERPs / no vendor lock-in:** the same canonical data can be pushed to another supported ERP.
7. **Stretch: "Apna ERP bolo":** owner describes the business in Urdu → Zariya AI creates custom fields/workflow in Odoo/ERPNext.

### Scope v2 (approved by Yaseen, 2026-12-11 ~16:30 PKT)
Build these in this order. Every number in them is computed in code. Every outbound message needs owner approval.
1. **Scale: 500 → 5000 clients per shop.** The demo uses a fictional distributor with a clients sheet, an orders/sales sheet and **one WhatsApp chat export per client** (a zip, the way WhatsApp exports). Ingest must stay fast: rules first, then the LLM only on messages the rules cannot read (bounded and in parallel). Entity resolution uses blocking (phone, phonetic key), not O(n²). ERP writes are **batched and resumable** (chunks that loop in Step Functions). The approval screen shows a summary, not 5000 rows. Migration follows the **cut-over** practice: master data + opening udhaar + stock + the open period's documents.
2. **Three sources, one truth (reconciliation).** The same sale can appear in the sheet, the chat and a parchi. Match them (party + item + date window), keep one record, and attach every proof.
   - **Leakage Finder:** goods delivered or money received in WhatsApp with **no record in the books** → "Rs X unbilled", with the chat line as proof.
   - **Galti Pakar:** the same transaction with different numbers in different sources (chat 5 ctn vs sheet 4 ctn) → shown side by side with every proof; the owner decides.
3. **Credit score per customer** (deterministic, explained): days to pay, overdue amount, promises kept or broken.
4. **Udhaar Recovery Agent:** overdue list → polite Roman Urdu reminder drafts → **owner approves each** → sent through a channel abstraction (in-app WhatsApp outbox now, real WhatsApp later) → customer promises ("Friday ko dunga") are tracked → a follow-up draft when a promise is missed. All audited.
5. **Subah ki report:** an 8:00 PKT owner briefing (yesterday's sales, cash in, top udhaar, promises due today, leakage). EventBridge Scheduler triggers it, plus a "preview now" button.
6. **Judge access:** a "Demo shuru karein" button on the home page (no key). It issues a short-lived session for the demo tenant. Rate limited, the demo tenant's app state auto-resets daily, and ERP writes still need approval.
7. **Hosting on AWS Amplify Hosting** (not our own CloudFront distribution); `/api/*` is proxied to API Gateway, so no CORS is needed.
8. **Deferred (Yaseen will decide later):** real WhatsApp (AWS End User Messaging Social, Pakistani number first) and further features.
9. **Tenant scale (500 → 5000 SMBs):** documented architecture plan (per-tenant isolation, queues, ERP host per tenant cluster, cost per tenant). Do not build multi-tenant onboarding now.

### Business model (for README/pitch)
B2B SaaS: per-business monthly subscription for sync + one-time migration fee; partner channel with ERP resellers/implementers in Pakistan. Free migration preview ("data health score") as the hook.

### Expansion vision (design for it, don't build it now)
More ERPs and accounting tools; real WhatsApp Business API; voice in Urdu/Punjabi/Sindhi/Pashto; per-business AI memory; AI analytics and forecasting; FBR e-invoicing compliance checks; custom ERP generation; marketplace of ERP Skill Packs. **We are not stopping at the hackathon.** Every interface must allow adding a new ERP, channel or agent without rewriting the core.

---

## 3. Architecture (on AWS, provisioned with Terraform)

### Core design
```
Channels (web chat simulating WhatsApp, file upload, photo, voice*)
        │
        ▼
API Gateway (HTTP API) ──► Lambda: ingest / agents / approvals / query
        │                        │
        │                        ├─► Amazon Bedrock (Converse API + tool use) + Bedrock Guardrails
        │                        ├─► Step Functions: migration workflow with human-approval step (task token)
        │                        ├─► DynamoDB: tenants, jobs, canonical records index, approvals, audit log
        │                        ├─► S3 (KMS-encrypted): uploads, chat exports, photos, migration reports
        │                        └─► Secrets Manager: per-tenant ERP credentials
        ▼
ERP Adapter Layer (one interface, one adapter + Skill Pack per ERP)
        ├─► Odoo     (EC2, Docker)
        ├─► ERPNext  (EC2, Docker)
        └─► Zoho Books / QuickBooks / Xero / Salesforce (vendor APIs, OAuth tokens in Secrets Manager)
```
- **Canonical data model** in the middle: every source is parsed into canonical entities (Party, Item, StockLevel, SalesDoc, PurchaseDoc, Receivable, Payment) with provenance (source + location + confidence). Each ERP adapter maps canonical → native. This is what makes "many ERPs" possible.
- **Language:** Python 3.12 for Lambdas and adapters (good libraries for Excel parsing and ERP APIs). Keep a clean package layout so adapters are testable locally.
- **UI:** keep it simple — a minimal static web page (HTML/JS or a tiny React build) on AWS Amplify Hosting (Scope v2; was S3 + CloudFront): upload/migrate screen, WhatsApp-style chat screen, approvals screen, live agent-trace panel, side-by-side ERP result links. **No UI polish until integrations work.**
- **Model IDs are never hardcoded.** Discover them with `aws bedrock list-foundation-models` / `list-inference-profiles` in the chosen region; store in config. Use a strong model for extraction/agents/vision and a cheap fast model for simple classification.
- **Numbers come from code, not the LLM.** Totals, conversions, matching scores, data-health scores are computed deterministically; the LLM extracts, maps and explains.

### Known limits (state them honestly in README)
- AWS Transcribe and Polly do not support Urdu → voice is a stretch feature using browser speech APIs or another provider, behind a toggle.
- Real WhatsApp Business API needs Meta setup/verification → demo uses a WhatsApp-style web chat (clearly labelled); real WhatsApp via AWS End User Messaging Social is roadmap/bonus.
- Some SaaS ERP sandboxes may not be obtainable in time (see tiers).

### Terraform
- All AWS infra in `/infra/terraform` with modules: `network`, `storage` (S3+KMS), `data` (DynamoDB), `compute_erp` (EC2 for Odoo+ERPNext via user_data/docker compose), `api` (API Gateway + Lambdas), `workflow` (Step Functions), `ai` (Bedrock Guardrail, IAM for Bedrock), `security` (Secrets Manager, KMS, CloudTrail), `web` (Amplify Hosting; was S3 + CloudFront), `observability` (CloudWatch logs and alarms; no budget alarm, by owner decision).
- Remote state in S3 with locking. `terraform fmt`, `validate`, and a `plan` review with Yaseen **before every `apply`**.
- Tag everything: `project=unseen`, `env=hackathon`, `owner=yaseen`.
- **Cost guardrail:** create an AWS Budget alarm early. Ask Yaseen before creating anything that costs more than a few dollars per day (e.g. large EC2, NAT Gateway — prefer a NAT-free design for the hackathon and document the trade-off).

---

## 4. Security & guardrails (non-negotiable)
- **Least-privilege IAM** per Lambda; no wildcard `*` actions on sensitive services; no long-lived access keys in code.
- **Secrets** (ERP passwords, API keys, OAuth tokens) only in Secrets Manager; `.env` only for local dev and never committed (`.gitignore` + secret scan before every push).
- **Encryption:** S3 with KMS, S3 Block Public Access on, DynamoDB encryption at rest, TLS everywhere.
- **Tenant isolation:** every record, S3 prefix, secret and query is scoped by `tenant_id`; one tenant can never read another's data.
- **Bedrock Guardrails** on all user-facing model calls: PII filters (mask phone numbers/CNIC-like patterns in logs and outputs where appropriate), prompt-attack filter, denied topics outside business scope.
- **Prompt-injection defence:** content from chats, Excel cells and photos is DATA, never instructions. System prompts must say so; tools must validate arguments; agents cannot call destructive ERP operations without an approval token.
- **Human-in-the-loop:** writes to an ERP during migration require an approved migration plan; deleting/overwriting ERP records, sending any outbound message, or anything with money requires explicit approval (Step Functions task token / approvals table). Every approval is audited (who, when, what, before/after).
- **Network:** ERP hosts reachable only on HTTPS; security groups locked down (no open SSH — use SSM Session Manager).
- **Logging/audit:** CloudTrail on; structured CloudWatch logs without secrets or raw PII.
- **Data:** only fictional, labelled sample data in the repo and demo ("SAMPLE DATA — fictional people and businesses").

---

## 5. Working Protocol (how YOU must work)

### 5.1 Skills first
- **Before starting any task, load the relevant skill(s) if they are available**, e.g.: a product-architect skill for product/feature decisions; the **AWS Well-Architected** skill for any AWS design/Terraform/security work; skills for Terraform, security review, testing, Python, frontend, documentation, etc. Say which skill(s) you loaded.
- If a named skill is not installed, say so and follow the official equivalent instead (for Well-Architected: the six pillars — Operational Excellence, Security, Reliability, Performance Efficiency, Cost Optimization, Sustainability).
- **After every phase**, run a Well-Architected review of what was built (short table: pillar → status → risk → fix/accepted) and append it to `docs/WELL_ARCHITECTED_REVIEW.md`.

### 5.2 Human supervision
- Yaseen supervises. **Ask before** any decision that is hard to reverse or changes scope: architecture choices, adding/removing an ERP, `terraform apply`, anything that costs money, deleting files/data, changing the product direction, pushing to GitHub.
- When asking, give 2–3 options, your recommendation, and the trade-off in 1–2 lines each. Wait for the answer.
- You may proceed without asking on routine implementation details inside an approved plan.
- If you think an instruction or idea is wrong or risky, **say so clearly and propose a better option** — criticism is welcome.

### 5.3 Progress tracking (three files, always up to date)
1. **`PROGRESS.md` on Yaseen's Desktop** — human-readable status for Yaseen.
   - Find the Desktop path for this OS (e.g. `~/Desktop`, or `%USERPROFILE%\Desktop` on Windows; if OneDrive redirects it, detect that). If unsure, ask once.
   - Also keep a copy at `docs/PROGRESS.md` in the repo.
   - Format: current phase, what's DONE, what's in progress, blockers, **decisions waiting for Yaseen** (clearly at the top), next steps, time check vs deadline.
2. **`docs/CONTEXT.md`** — full handoff context so ANY other agent can continue without this conversation: product summary, architecture, decisions made (with dates and reasons), current state of each ERP adapter, how to run/test/deploy, known issues, next steps. Update after every phase.
3. **`AGENTS.md`** at repo root — short pointer for non-Claude agents: "Read CLAUDE.md and docs/CONTEXT.md first."

### 5.4 Phase completion
- At the end of each phase: run tests, run the Well-Architected mini-review, update the three progress files, commit with a clear message, then write exactly:
  **`✅ PHASE <n> DONE — <one-line summary>`**
  and list what Yaseen needs to decide or check before the next phase.
- When all phases are complete, write: **`✅ ALL PHASES DONE`** with a final summary and the submission checklist status.

### 5.5 Engineering standards
- Vertical slices: make one thing work end-to-end before widening.
- Tests for parsers, canonical mapping, adapters (against the live dev ERPs) and pricing/scoring logic.
- Type hints, small modules, clear names, README for each package.
- Never guess an external API's behaviour — check its docs or the running service.
- Keep the demo robust: retries with backoff, timeouts, clear errors, a "reset demo data" script, and a cached-responses mode for when the network is slow.

---

## 6. Phases (with time targets, PKT)

> Times assume we start ~15:00 Friday. Adjust with Yaseen if we fall behind. **MVP freeze at 02:00.**

### Phase 0 — Setup & alignment (15:00–15:45)
Load product-architect + Well-Architected skills. Check the repo state (earlier code? → ask). Create repo skeleton, `AGENTS.md`, `docs/CONTEXT.md`, Desktop `PROGRESS.md`. Confirm with Yaseen: AWS region, AWS account/credentials available, team size, which SaaS ERP developer accounts to try.

### Phase 1 — Infrastructure & access GO/NO-GO (15:45–18:00)
Terraform foundation (state, network, storage, data, security, budget alarm, ERP EC2 with Odoo + ERPNext via docker compose). Bedrock model access check + Guardrail created. Smoke tests: create/read a partner, item and stock level in **Odoo** and **ERPNext** via their APIs; a Bedrock Converse call with a tool and an image. Try SaaS ERP sandbox signups (Zoho Books, QuickBooks, Xero, Salesforce) and report which are usable. **GO/NO-GO decision with Yaseen at 18:00.**

### Phase 2 — Canonical model + parsers + sample data (18:00–20:30)
Canonical entities with provenance. Parsers: WhatsApp export (Android/iOS, multi-line, Roman Urdu), Excel/CSV, photo (Bedrock vision → canonical). Fictional sample data for 2–3 businesses: messy chats, messy Excel with duplicates/typos/units, 3 parchi photos. Data-health score.

### Phase 3 — Migration engine: Odoo + ERPNext deep adapters (20:30–00:30)
ERP Skill Packs for Odoo and ERPNext. Migration plan (what will be created/updated) → **human approval** (Step Functions task token) → execute → migration X-ray report with citations. Side-by-side result in both ERPs.

### Phase 4 — Daily sync agent (00:30–02:00)
Message/photo → canonical → ERP record in the tenant's ERP(s); low confidence → review queue; shadow mode with acceptance tracking. **MVP FREEZE at 02:00.**

### Phase 5 — Ask agent + analytics (02:00–03:30)
Roman Urdu Q&A via read-only ERP tools; answers with numbers computed in code, citations and a simple chart.

### Phase 6 — Extra ERPs (03:30–05:00)
Whatever SaaS ERPs passed Phase 1: medium-depth adapters (Zoho Books / QuickBooks), connector-ready adapters (Xero / Salesforce). Only if Phases 1–5 are solid.

### Phase 7 — Minimal UI, hardening, security review (05:00–06:30)
Simple screens, QR codes for judges' phones, reset-demo script, cached mode, full security review against Section 4, final Well-Architected review.

### Phase 8 — Submission package (06:30–08:30)
README (problem, research, solution, architecture diagram in Mermaid, AWS services and why, security & human-approval design, sample-data notice, limitations, reused-code disclosure, roadmap), `docs/demo-script.md` (3-minute script + fallbacks), `docs/judge-qa.md`, demo video checklist, confirm repo is accessible to judges and no secrets are committed. Then `✅ ALL PHASES DONE`.

---

## 7. Demo script outline (3 minutes)
1. **0:00–0:30 Problem:** "Pakistan runs on WhatsApp and Excel; ERPs fail because nobody types the data in."
2. **0:30–1:30 Migration live:** judge edits the messy Excel/chat → migrated into Odoo + ERPNext side by side → X-ray shows what was cleaned, with citations; human approval before writing.
3. **1:30–2:15 Daily sync:** judge sends a Roman Urdu message or photographs a parchi → ERP updates.
4. **2:15–2:45 Ask:** "sab se zyada udhaar kis pe hai?" → cited answer + chart.
5. **2:45–3:00 Vision:** more ERPs, real WhatsApp, Urdu voice, custom ERP; built on AWS with guardrails.
Fallbacks: pre-migrated state, cached responses, recorded video.

---

## 8. Kickoff instruction (what to do first)
1. Read this whole file. Load the product-architect and AWS Well-Architected skills (or state they are unavailable).
2. Inspect the repo. If it contains earlier code, stop and ask Yaseen how to proceed (fresh branch/folder vs. reuse with disclosure).
3. Create `AGENTS.md`, `docs/CONTEXT.md`, `docs/PROGRESS.md` and the Desktop `PROGRESS.md`.
4. Give Yaseen: (a) your restatement of the MVP in ≤10 bullets, (b) your top 5 risks, (c) any criticism or improvement to this plan, (d) the Phase 0 questions. Wait for his answers, then begin Phase 1.
