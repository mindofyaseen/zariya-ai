# KMS key, per-tenant ERP credential secrets, CloudTrail.
variable "name" { type = string }
variable "tenant_id" { type = string }
variable "saas_erps" { type = list(string) }

data "aws_caller_identity" "me" {}
data "aws_region" "r" {}

resource "aws_kms_key" "main" {
  description         = "${var.name} data key"
  enable_key_rotation = true
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "Root", Effect = "Allow", Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.me.account_id}:root" }, Action = "kms:*", Resource = "*" },
      { Sid = "CloudTrail", Effect = "Allow", Principal = { Service = "cloudtrail.amazonaws.com" }, Action = ["kms:GenerateDataKey*", "kms:DescribeKey"], Resource = "*" },
      { Sid = "Logs", Effect = "Allow", Principal = { Service = "logs.${data.aws_region.r.region}.amazonaws.com" }, Action = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"], Resource = "*" },
      { Sid = "CloudFrontOAC", Effect = "Allow", Principal = { Service = "cloudfront.amazonaws.com" }, Action = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey*"], Resource = "*" }
    ]
  })
}

resource "aws_kms_alias" "main" {
  name          = "alias/${var.name}"
  target_key_id = aws_kms_key.main.key_id
}

# Self-hosted ERP admin passwords are generated here and read by the ERP host at boot.
resource "random_password" "odoo" {
  length  = 24
  special = false
}
resource "random_password" "erpnext" {
  length  = 24
  special = false
}
resource "random_password" "odoo_master" {
  length  = 32
  special = false
}

resource "random_password" "dolibarr" {
  length  = 24
  special = false
}
resource "random_password" "dolibarr_db" {
  length  = 24
  special = false
}

resource "aws_secretsmanager_secret" "erp_bootstrap" {
  name       = "${var.name}/platform/erp-bootstrap"
  kms_key_id = aws_kms_key.main.arn
}
resource "aws_secretsmanager_secret_version" "erp_bootstrap" {
  secret_id = aws_secretsmanager_secret.erp_bootstrap.id
  secret_string = jsonencode({
    odoo_admin_password     = random_password.odoo.result
    odoo_master_password    = random_password.odoo_master.result
    erpnext_admin_password  = random_password.erpnext.result
    dolibarr_admin_password = random_password.dolibarr.result
    dolibarr_db_password    = random_password.dolibarr_db.result
  })
}

# Per-tenant ERP credentials. Self-hosted ones are filled by scripts/bootstrap_erps.py;
# SaaS ones are filled by the owner (see docs/ERP_CREDENTIALS.md). Values are never in git.
resource "aws_secretsmanager_secret" "tenant_erp" {
  for_each   = toset(concat(["odoo", "erpnext"], var.saas_erps))
  name       = "${var.name}/tenant/${var.tenant_id}/erp/${each.key}"
  kms_key_id = aws_kms_key.main.arn
}

resource "aws_s3_bucket" "trail" {
  bucket        = "${var.name}-cloudtrail-${data.aws_caller_identity.me.account_id}"
  force_destroy = true
}
resource "aws_s3_bucket_public_access_block" "trail" {
  bucket                  = aws_s3_bucket.trail.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_policy" "trail" {
  bucket = aws_s3_bucket.trail.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "AclCheck", Effect = "Allow", Principal = { Service = "cloudtrail.amazonaws.com" }, Action = "s3:GetBucketAcl", Resource = aws_s3_bucket.trail.arn },
      { Sid = "Write", Effect = "Allow", Principal = { Service = "cloudtrail.amazonaws.com" }, Action = "s3:PutObject", Resource = "${aws_s3_bucket.trail.arn}/AWSLogs/${data.aws_caller_identity.me.account_id}/*", Condition = { StringEquals = { "s3:x-amz-acl" = "bucket-owner-full-control" } } },
      { Sid = "TLSOnly", Effect = "Deny", Principal = "*", Action = "s3:*", Resource = [aws_s3_bucket.trail.arn, "${aws_s3_bucket.trail.arn}/*"], Condition = { Bool = { "aws:SecureTransport" = "false" } } }
    ]
  })
}
resource "aws_cloudtrail" "main" {
  name                       = var.name
  s3_bucket_name             = aws_s3_bucket.trail.id
  kms_key_id                 = aws_kms_key.main.arn
  is_multi_region_trail      = false
  enable_log_file_validation = true
  depends_on                 = [aws_s3_bucket_policy.trail]
}

output "kms_key_arn" { value = aws_kms_key.main.arn }
output "erp_bootstrap_secret_arn" { value = aws_secretsmanager_secret.erp_bootstrap.arn }
output "tenant_secret_arns" { value = { for k, s in aws_secretsmanager_secret.tenant_erp : k => s.arn } }
output "secret_prefix_arn" { value = "arn:aws:secretsmanager:${data.aws_region.r.region}:${data.aws_caller_identity.me.account_id}:secret:${var.name}/tenant/*" }
