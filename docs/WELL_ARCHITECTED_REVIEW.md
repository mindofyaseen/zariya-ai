# Well-Architected review (end of build, 2026-12-11)

Scope: everything in `infra/terraform` plus the app. Status: ✅ good · ⚠️ accepted risk · ❌ gap.

| Pillar | Status | Evidence | Risk / fix |
|---|---|---|---|
| Operational excellence | ✅ | All infra in Terraform with remote state; plan → review → apply; structured logs; CloudWatch dashboard + alarms (api/worker errors, migration failed); X-Ray on Lambdas and SFN; `reset_demo.py`; `e2e_cloud.py` smoke test; 24 offline tests | ⚠️ No CI pipeline yet. Add GitHub Actions (pytest + `terraform validate`). |
| Security | ✅ | Least-privilege role per Lambda; tenant-scoped S3/Secrets/IAM; KMS everywhere; S3 BPA + TLS-only policy; CloudFront OAC; Guardrails on model calls; data is not instructions; approval bound to the plan hash; audit log; CloudTrail with validation; SSM, no SSH; phones masked in logs | ⚠️ Demo-key auth instead of Cognito. ⚠️ ERPNext MariaDB default root password (inside the Docker network only). ⚠️ ERP host ports 80/443 open to the world (needed for TLS issuance and the demo). Before production: add Cognito, a WAF on CloudFront and the ERP host, and rotate DB passwords. |
| Reliability | ✅ | Step Functions with retries + catch → MarkFailed; idempotent ERP writes (link map per job); DynamoDB PITR; S3 versioning; Bedrock model fallback chain | ⚠️ A single EC2 hosts both demo ERPs (single AZ). Production: the customer's own ERP, or a managed multi-AZ deployment. |
| Performance efficiency | ✅ | Serverless and on-demand; cheap model for routing, strong model only for extraction/vision; deterministic parsers do the heavy lifting; CloudFront caching for static files | Migration ~45 s for the sample set; Ask ~1 s. Batch ERP calls for books much larger than the sample. |
| Cost optimization | ✅ | No NAT gateway; pay-per-request DynamoDB; Lambda; Nova models until Claude access; an LLM response cache for dev | ⚠️ No budget alarm (owner decision). The t3.xlarge ERP host is the main fixed cost: stop it after the hackathon. |
| Sustainability | ✅ | Serverless scales to zero; small models where they are enough; one shared ERP host | Use Graviton for the ERP host in production. |


## Scope v2 review (2026-12-11, evening)

| Pillar | Status | Risk | Fix / accepted |
|---|---|---|---|
| Operational Excellence | Schedules (morning report, demo reset) are Terraform-managed; web deploy is scripted (`deploy_web.py`); every agent action is audited. | Manual Amplify deploys are not tied to git. | Accepted for the hackathon; connect the repo later. |
| Security | Outbound messages need an approval id at the channel; judge sessions are HMAC-signed, 2 h, demo tenant only, rate limited; secret in Secrets Manager; scheduler role can only invoke the worker (SourceAccount condition). | Behind the Amplify proxy, per-IP limits may see a shared IP. | Global 300/h cap as backstop; ERP writes still need approval. |
| Reliability | ERP writes are chunked, checkpointed every 200 and resumable; a re-run skips linked records; ids are unique per document. | One EC2 hosts both ERPs. | Accepted for the demo; documented. |
| Performance Efficiency | Rules first, bounded parallel LLM; blocking-based resolution; 500 set parses in ~40 s on AWS, 5,000 in 13.5 s locally (rules). | Bedrock latency at the AI step. | Cap on AI messages; cached mode for the demo. |
| Cost Optimization | Cut-over writes about 1/3 of the history; serverless pay-per-use; DynamoDB TTL cleans rate counters. | No budget alarm (owner decision). | Accepted. |
| Sustainability | Fewer LLM calls (rules read ~98% of messages); no always-on compute except the demo ERP host. | ERP host runs 24/7. | Stop it after the hackathon. |


## Scope v3 review (2026-12-11, night)

Mini-review against the six pillars (the full aws-well-architected-review skill run is left for after the hackathon).

| Pillar | Status | Risk | Fix / accepted |
|---|---|---|---|
| Operational Excellence | Per-business usage metering + EMF metrics; admin overview shows health (green/amber/red) with reasons per business; schedules fan out per business; scripted cloud E2E. | No alarms on per-business metrics yet. | Next: CloudWatch alarms on guardrail blocks and ERP write errors. |
| Security | Roles per route (one table, tested); keys stored as SHA-256 hashes; admin impersonation audited; credentials API never returns values; 9 guardrail layers with PII-masked events; network needs two-sided consent and shows only shared documents; Dolibarr login API kept off. | Admin key is a long-lived shared secret. | Accepted for the demo; move to Cognito/IAM Identity Center later. |
| Reliability | Optimistic concurrency on every decision; resumable chunked writes; per-ERP writer limit (Dolibarr 1); one business failing never stops the morning report for others. | Third ERP on the same EC2 host. | Memory-capped containers; host has 13 GB free. |
| Performance Efficiency | Insights cached 30 s per warm Lambda; ERPNext reads paged; agent capped at 6 steps and 5,000 chars per tool result. | Admin overview reads every business (N queries). | Fine at demo scale; pre-aggregate per business later. |
| Cost Optimization | Dolibarr added with no new resource; estimated cost per business shown in the admin view (~$0.03 so far). | Estimates, not billing data. | Labelled as estimate; Cost Explorer is the truth. |
| Sustainability | Rules first, LLM only where needed; fallback models use deterministic wording (fewer tokens). | ERP host 24/7. | Stop after the hackathon. |

## Review — 2026-12-11 night (case study + disaster recovery)
| Pillar | Status | Risk | Fix / accepted |
|---|---|---|---|
| Reliability | Two web front doors; DynamoDB PITR + deletion protection; S3 versioning; daily ERP snapshots (DLM, keep 7); DR status API + runbook | Single region; snapshots are crash-consistent; one ERP host | Accepted for hackathon; cross-region copy + nightly DB dumps on roadmap |
| Security | Per-business Odoo database; keys in `#fragment` links never reach servers; DR IAM is describe-only (ec2:DescribeSnapshots needs `*`) | Shared Odoo server/admin user across 2 businesses | Accepted; per-tenant ERP hosts in the tenant-scale plan |
| Operational excellence | Links stamped with the ERP instance; scripts for adding a business database | Manual SSM scripts on the host | Captured in `scripts/erp_host/`; documented in runbook |
| Performance efficiency | No change | — | — |
| Cost optimization | Snapshots ~$1-2/month; no new always-on resources | EC2 ~ $4/day while running | Stop the host after the hackathon |
| Sustainability | Incremental snapshots, 7-day retention | — | — |
