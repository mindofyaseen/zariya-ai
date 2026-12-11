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
