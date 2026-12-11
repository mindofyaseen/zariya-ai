# Zariya AI: Scope v3 plan (draft for Yaseen's approval)

_Written 2026-12-11 evening PKT. Status: **APPROVED by Yaseen (2026-12-11) and BUILT**, see "Build status" at the end._

## Direction from Yaseen (2026-12-11)
- Focus on features and shipping. Slides, video and submission come later.
- Backend first. No heavy UI: Yaseen's partner rebuilds the UI later, so every feature is an API with an OpenAPI spec, plus only a bare test page where needed.
- Build an **agentic ERP agent**: one AI layer that works on top of *any* ERP, so a business never needs a separate AI inside its ERP.
- Work toward **every ERP in the market**: list which developer accounts Yaseen must create.
- The product is **dynamic and multi-business**: many businesses, each with its own ERP(s), settings and data, plus a **platform admin dashboard** to monitor and manage all of them.
- Proper **guardrails** throughout.
- Features and twists that excite judges.
- Real WhatsApp: **not now** (Yaseen gives the number later).
- Stay on AWS.

This replaces the earlier rule "do not build multi-tenant onboarding now" (Scope v2 item 9).

## What exists today (checked in code)
- `adapters/base.py`: one `ERPAdapter` interface; `registry.py` with 9 adapters. Odoo + ERPNext live; 7 SaaS adapters coded, never live-tested.
- Two Bedrock Guardrails (user + data), applied on every model call (`ai/bedrock.py`).
- Ask = single tool pick (router), not a multi-step agent.
- Tenancy: access key → tenant from one secret; `OWN_BUSINESS` is a global env var; no tenant registry, roles or admin.

## Phases

### Phase A: Multi-business platform core
- Tenant registry (`platform` partition): profile (name, own business names, city, ERPs, settings: shadow mode, approval thresholds), status, created.
- Roles: `platform_admin`, `owner`, `staff`, `judge`. Keys and sessions carry (tenant, role); every route checks the role.
- Onboarding API: create business → owner key issued once (stored hashed). Connect ERP: credentials go straight to Secrets Manager under the tenant prefix, are validated with `health()`, and are never returned.
- Replace the global `OWN_BUSINESS` with the tenant profile.
- Usage metering per tenant (messages, LLM calls + tokens, ERP writes, approvals) → cost per tenant.
- A second fictional demo business so multi-tenancy is visible.

### Phase B: Zariya Agent, an agentic ERP layer
- Bedrock Converse tool-use loop (plan → call tools → observe → answer), max steps and time budget.
- Tools are **generated from adapter capabilities** (`supports()`), so the same agent works on Odoo, ERPNext, QuickBooks and any future ERP. Plus Zariya tools: insights, credit score, findings, recovery drafts, morning report.
- Read tools run directly. **Write tools only create proposals**; the ERP write happens after owner approval (enforced in code, not in the prompt). No delete tool exists.
- Cross-ERP questions ("Odoo aur ERPNext mein farq?").
- Per-business memory (aliases, preferences, facts the owner confirmed).
- Full step trace stored and returned (for the agent-trace panel).
- Numbers come from tools; the final answer is checked against the tool results.

### Phase C: Guardrails 2.0
- Policy engine: every tool has a risk level (read / propose / write / destructive); per-tenant policy (amount thresholds, shadow mode, blocked operations).
- Layers: Bedrock Guardrail → content-is-data prompts → JSON-schema validation of tool arguments → tenant scoping → policy check → numbers verifier → human approval token → audit.
- Guardrail event log + API; blocked attempts are visible ("kis layer ne roka").
- Red-team test suite: prompt injection in chats, Excel cells, parchi text and questions; asserts no write and no cross-tenant read.

### Phase D: ERP coverage
- Adapter conformance kit: one contract test suite every adapter runs; a capability matrix endpoint with honest tiers.
- Read methods (receivables, sales, stock) on every SaaS adapter so the agent works on all of them.
- Live-test each SaaS adapter as soon as Yaseen's sandbox account exists.
- New adapters: **Sage Accounting**, **Tally Prime** (widely used in South Asia; XML over HTTP on the owner's PC), and an open-source one we can self-host without any account (**Dolibarr**, needs Yaseen's OK for the EC2 change).

### Phase E: Platform admin (backend + bare page)
- `/api/admin/*` (platform_admin only, audited): all businesses with health (ERP connection, last sync, errors, pending approvals, data health score, money found, recovery rate, LLM cost), platform totals, cross-tenant audit view, suspend/resume a business.
- CloudWatch per-tenant metrics (EMF) + alarms on error rate.
- OpenAPI spec for the partner's UI rebuild.

### Phase F: Juicy features and twists
1. **"Paisa Mila" meter:** one number per business and for the platform: unbilled leakage + recoverable udhaar + mismatches resolved.
2. **Udhaar risk alert at sale time:** a new credit sale to a D-rated customer → the agent warns before proposing ("45 din purana udhaar hai, phir bhi udhaar dena hai?").
3. **ERP badlo, 1 click:** read from ERP A through its adapter → canonical → write to ERP B. No vendor lock-in, shown live.
4. **Cash forecast from promises:** expected collections for the next 7 days from tracked promises and each customer's history (deterministic).
5. **Zariya Network (twist):** two businesses on Zariya (distributor + retailer) consent to link; their books match each other automatically and disagreements show up on both sides. Only consented, minimal fields are shared.
6. **ERP drift detector:** someone edits the ERP directly, and it no longer matches the source proof → flagged.
7. **Staff discrepancy view (People & Teams):** per staff member, how often their entries disagree with other sources (facts only, no accusation).
8. Stretch: **"Apna ERP bolo":** owner describes the business → proposed custom fields in Odoo/ERPNext → approval → created.

### Phase G: Hardening and release
Tests, security review, AWS Well-Architected review (skill), `terraform plan` → Yaseen OK → apply, deploy, cloud E2E, update CONTEXT/progress. Then report **Done**.

## ERP accounts Yaseen should create (free unless noted)
| ERP | Where | Effort | Notes |
|---|---|---|---|
| QuickBooks Online | developer.intuit.com | ~10 min | Free sandbox company |
| Xero | developer.xero.com | ~10 min | Free Demo Company |
| Zoho Books | zoho.com/books + api-console.zoho.com | ~15 min | Trial org + Self Client |
| Salesforce | developer.salesforce.com (Developer Edition) | ~15 min | Free |
| Sage Accounting | developer.sage.com | ~20 min | Free; trial business in UK/IE/CA |
| Dynamics 365 Business Central | Microsoft BC trial + Entra app registration | ~30–45 min | Needs a work (non-Gmail) email |
| Tally Prime | Install on a Windows PC | ~20 min | Local XML API on port 9000; educational mode has date limits |
| NetSuite | Sales rep / partner only | days–weeks | Skip for now |
| SAP Business One | Partner only | days–weeks | Skip for now |
| Odoo, ERPNext (+ Dolibarr) | Self-hosted on our EC2 | none | Already live (Dolibarr proposed) |

## Risks
- Volume: A–G is roughly 10–14 hours of work. The 09:00 submission still stands, so we keep a cut line (below).
- Changing auth/tenancy touches every route: the judge session and demo must keep working throughout.
- Nova instead of Claude until the Anthropic form is approved: the agent loop is weaker on Nova.

## Cut line (if time runs short)
Must: A, B, C, E (backend). Should: F1–F4, D (contract kit + live tests for accounts that exist). Could: F5–F8, new adapters.


## Build status (2026-12-11, night)

| Phase | Status | Where |
|---|---|---|
| A. Multi-business core | Done: tenant registry, 5 roles (owner, staff, judge, platform_admin, platform_viewer), hashed `zk_` keys, profiles + type-checked settings, suspend/resume, usage metering (per business, per month) + CloudWatch EMF | `platform.py`, `context.py`, `service/api.py` |
| B. Zariya Agent | Done: multi-step tool loop over any connected ERP; tools generated from each adapter's capabilities; writes only as pending proposals; business memory; offline rule planner | `agent.py`, `POST /api/agent` |
| C. Guardrails 2.0 | Done: 9 layers (`GET /api/guardrails/layers`), event log with PII masked, red-team tests | `policy.py`, `tests/test_v3_platform.py` |
| D. ERP coverage | Dolibarr: **deep, live** (self-hosted on the ERP host, adapter live-tested). Tally + Sage: connector tier (built from docs, unit-tested, not live). Honest capability matrix `GET /api/erps/capabilities` | `adapters/dolibarr.py`, `tally.py`, `sage.py` |
| E. Admin API + bare page | Done: `/api/admin/*`, OpenAPI from the route table (`docs/openapi.json`, `/api/openapi.json`), `web/admin.html` (judge read-only view) | |
| F. Twists | Done: Paisa Mila meter, udhaar risk check, cash forecast, ERP badlo (export from one ERP, plan, approve, write to another), Zariya Network (two businesses, consent, matched books), ERP drift detector, staff discrepancy view. **Not built:** Apna ERP bolo (stretch). | `money.py`, `risk.py`, `network.py`, `drift.py`, `staff.py` |
| G. Hardening | 67 tests pass; terraform applied; cloud E2E (`scripts/setup_network_demo.py`) passes; WA mini-review appended | |

Conflict handling: optimistic concurrency on every decision (`store.transition` / `put_new`): a proposal is claimed before its ERP write, so a double click or two approvers can never write twice; findings, drift items and network items are "first decision wins" (409 conflict after that); a soft decision (`investigate`) can be replaced by one final decision; network decisions are stored per side, so two businesses never overwrite each other.
