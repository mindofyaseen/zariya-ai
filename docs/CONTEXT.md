# Context and decisions log

Short record of *why* things are the way they are. Newest first.

| Date (PKT) | Decision | Why |
|---|---|---|
| 2026-12-11 | **Scope v2 approved** (Yaseen, ~16:30): scale to 500/5,000 customers, reconciliation (Leakage Finder, Galti Pakar), credit score, Udhaar Recovery Agent, Subah ki report, judge button, Amplify Hosting. Real WhatsApp deferred. | Make the demo realistic at distributor scale and add owner-visible value beyond migration. |
| 2026-12-11 | **Cut-over migration:** default cut-over = first day of the latest month; older book sales and payments fold into opening udhaar (dated cut-over − 1); WhatsApp-only documents are held as findings, never written. | Standard ERP go-live practice; keeps ERP writes to about 1/3 and keeps unverified chat entries out of the books. |
| 2026-12-11 | Insights (credit, findings, daily series) are computed **before** cut-over, from the full history; stored at `insights/latest.json` + `insights/held.json`. | Credit and leakage need the whole history. |
| 2026-12-11 | Document ids are content hashes; identical same-day documents get a `-2` suffix (`migration.unique_ids`) and a warning. | Two real identical payments were collapsing into one ERP write. |
| 2026-12-11 | Step Functions loops chunks per ERP (`MoreToWrite`, max 40 chunks); each chunk stops 120 s before the Lambda limit and checkpoints links every 200 writes. | 16k writes do not fit in one 15-minute Lambda. |
| 2026-12-11 | **Amplify Hosting (classic, manual deploys, `aws_amplify_app`) with a 200 rewrite `/api/<*>` to API Gateway.** CloudFront distribution kept as a fallback for now. | Amplify Gen 3 routes cannot proxy to an outside URL; classic Amplify custom rules can, which keeps one origin and no CORS. |
| 2026-12-11 | Judge sessions are stateless HMAC tokens (`zs1.<tenant>.<exp>.<sig>`), 2 h, signed with `session_secret` in the demo-keys secret. Rate limit: 20/h per IP hash + 300/h overall. Daily `demo_reset` at 04:00 PKT clears drafts, outbox, finding decisions and reports and expires pending proposals; ERP data and audit stay. | No database for sessions; behind the Amplify proxy the IP can be shared, so a global cap is the backstop. |
| 2026-12-11 | Recovery reminders are **templates filled with numbers from code**; the owner approves each one; the channel refuses to send without an approval id. | Amounts in a customer message must equal the books; outbound messages are a risky action. |
| 2026-12-11 | **Parchi photos: the model only transcribes; rules build the transaction** (`parsers/photo.py::parchi_events`). | On Amazon Nova, model-built events from photos were wrong (a "Total" line became a second purchase, our own letterhead was read as a purchase, "12 X 720" became 1 kg). The transcript itself was correct, so the numbers and structure now come from code. This also follows "numbers from code". |
| 2026-12-11 | The tenant profile has `own_business` (env `ZARIYA_OWN_BUSINESS`). | A parchi on our own letterhead is a **sale**; a bill addressed "To: <us>" is a **purchase**. |
| 2026-12-11 | A cash amount said with a sale ("2000 cash mila") is the sale's `paid` and **not** a separate payment. | It was being counted twice. `extract/events.py::_drop_double_payments`. |
| 2026-12-11 | Odoo document lines fall back to the product's UoM when the written unit is in another category. | "Dalda 5kg × 5" must not post as 5 kg of a per-unit product. |
| 2026-12-11 | **Rebrand UNSEEN → Zariya AI**, repo `mindofyaseen/zariya-ai`. **AWS resources keep the `unseen` prefix.** | Renaming already-provisioned resources (state bucket, KMS alias, table, buckets, roles, secrets) would force destroy/recreate with no user benefit. The prefix is internal only. |
| 2026-12-11 | UI theme comes from the logo: navy `#131929` and green `#14b981`. The chart series uses `#0f9e6e` (light) / `#14b981` (dark). | The brand is consistent, and the series colours were checked with the dataviz palette validator (lightness, chroma, contrast all PASS). |
| 2026-12-11 | CloudFront serves the web app and proxies `/api/*` to the HTTP API. | One origin, so the API needs no CORS. TLS throughout, managed security headers, and a single URL for judges. |
| 2026-12-11 | The worker role has `s3:ListBucket` limited to prefix `tenants/*`. | Without it, a missing object returns AccessDenied instead of NoSuchKey, and the first migration failed on a not-yet-existing `links/*.json`. |
| 2026-12-11 | The Step Functions ARN is built deterministically in the api module. | It breaks a Terraform cycle (state machine → worker ARN → api env → state machine ARN). |
| 2026-12-11 | **Bedrock model chains:** strong = Claude Opus 4.6 → Opus 4.5 → Nova Pro; fast = Nova 2 Lite → Nova Pro. | Anthropic models need the use-case form (still pending), so Nova serves meanwhile. The chain is config, not code. |
| 2026-12-11 | Ask answers use a **template** by default (`ZARIYA_ASK_PHRASING=template`). | LLM phrasing was awkward in Roman Urdu, and templates guarantee the numbers. |
| 2026-12-11 | The party resolver merges names whose *distinctive* words match ("Bilal Store" = "Bilal General Store", "Akram" = "Haji Akram & Sons"), but only when exactly one party matches. | It removes duplicate customers in the ERPs without risky over-merging. |
| 2026-12-11 | ERPs are self-hosted on one EC2 (Docker): Odoo 18 + ERPNext v16 behind Caddy with sslip.io hostnames, admin via SSM only. | Two real deep ERPs that we control for a live demo; there is no SaaS trial dependency. |
| 2026-12-11 | No budget alarm. | Owner decision. |
| 2026-12-11 | Region us-east-1. | Owner decision; best Bedrock model availability. |

## Operational notes
- **ERPNext MariaDB root password** is the `frappe_docker` default (`admin`) and is only reachable inside the Docker network on the ERP host. Change it before using the host for anything other than the demo.
- Demo reset: `scripts/reset_demo.py` drops and re-initialises both ERP databases over SSM, then runs `scripts/bootstrap_erps.py`, which redoes company setup and API keys and refreshes tenant secrets.
- Demo access key: `terraform output -raw demo_key` (stored in Secrets Manager `unseen/platform/demo-keys`, which also holds the judge-session signing secret).
- Web deploy: `python scripts/deploy_web.py` (Amplify app `terraform output amplify_app_id`). App URL: `terraform output amplify_url`.
- Schedules: `unseen-morning-report` (08:00 Asia/Karachi) and `unseen-demo-reset` (04:00) invoke the worker with `{action, tenant}`.
- Scale sample sets: `python scripts/make_scale_data.py --clients 500|5000` (fictional, with `answer_key.json`).
