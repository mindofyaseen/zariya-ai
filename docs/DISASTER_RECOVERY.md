# Zariya AI — Disaster Recovery (DR)

Live status: **admin page → "Disaster recovery"** (`GET /api/admin/dr`, admin or judge view, read-only).

## What protects each layer

| Layer | Protection | RPO (data we can lose) | RTO (time to be back) |
|---|---|---|---|
| Web app | **Two independent front doors**: AWS Amplify Hosting (primary) `https://main.dmu9vgoho7rgs.amplifyapp.com` and S3 + CloudFront (standby) `https://d226znrby6i946.cloudfront.net`. Same build, both proxy `/api/*` to the same API Gateway. | 0 | ~1 min (use the other URL) |
| App data (DynamoDB) | Point-in-time recovery (any second of the last 35 days), KMS encryption, **deletion protection on** | ~5 min | 20–40 min |
| Files (S3: uploads, chat exports, reports) | Versioning (every overwrite/delete keeps the old version), KMS, Block Public Access | 0 | minutes |
| Self-hosted ERPs (Odoo, ERPNext, Dolibarr on one EC2) | **Data Lifecycle Manager**: daily snapshot of the whole host at 03:00 PKT, last 7 kept (Terraform module `backup`) | 24 h | 20–30 min |
| ERP credentials | Secrets Manager (managed, multi-AZ) | 0 | — |
| Infrastructure | Everything is Terraform (`infra/terraform`), state in S3 with locking | 0 | ~30 min |
| Lambdas / API / Step Functions | Regional, multi-AZ by design; code is a build artifact (`scripts/build_lambda.py`) | 0 | minutes (redeploy) |

## Runbooks

### 1. Amplify (primary web) is down
1. Open the standby: `https://d226znrby6i946.cloudfront.net` — same app, same keys, same data.
2. If the build itself is broken: `python scripts/deploy_web.py` redeploys Amplify; `terraform apply -target=module.web` re-uploads the standby.
3. (With a custom domain later: point the DNS record to the other door; Route 53 health-check failover can do it automatically.)

### 2. Someone deleted / corrupted app data (DynamoDB)
1. Pick the time just before the mistake.
2. `aws dynamodb restore-table-to-point-in-time --source-table-name unseen --target-table-name unseen-restored --restore-date-time <ISO time>`
3. Point the Lambdas at the restored table (`table_name` in Terraform, or the `ZARIYA_TABLE` env var) and apply. Deletion protection stops the table itself from being deleted.

### 3. A file was overwritten or deleted (S3)
`aws s3api list-object-versions --bucket unseen-uploads-<account> --prefix tenants/<tenant>/...` then copy the wanted version back.

### 4. ERP host is lost or an ERP database is corrupted
1. EC2 → Snapshots, tag `backup = dlm-daily` → newest completed snapshot.
2. Create an AMI from it (or a volume) and launch a t3.xlarge in the same subnet with the `unseen-erp` security group and instance profile.
3. Move the Elastic IP to the new instance (the sslip.io hostnames follow the IP, so ERP URLs do not change).
4. Check `/api/erps/<erp>/test` for each business.
5. Zariya keeps a link map (our record → ERP record) per business. It is stamped with the ERP instance (URL + database), so if a database is replaced, the next migration rewrites it instead of skipping. After restoring to an *older* snapshot, re-run the business's last migration: it is idempotent and re-creates only what is missing.

### 5. Whole infrastructure must be rebuilt
`cd infra/terraform/envs/hackathon && terraform apply` (after a plan review), then `scripts/bootstrap_erps.py`, `scripts/bootstrap_dolibarr.py`, `scripts/erp_host/*.sh`, and `scripts/setup_case_study.py`.

## Not covered yet (roadmap; adds cost)
- **Whole-region outage (us-east-1):** cross-region snapshot copy, DynamoDB global table or cross-region backup, a second API stack + Route 53 failover.
- **Application-consistent DB dumps** of each ERP to S3 (snapshots are crash-consistent; Postgres/MariaDB recover from that, but a nightly `pg_dump`/`mysqldump` is the next step).
- A quarterly **restore drill** with a written time measurement.
