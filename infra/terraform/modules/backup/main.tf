# Disaster recovery for the self-hosted ERPs (Odoo, ERPNext, Dolibarr live on one EC2 host):
# Data Lifecycle Manager takes a crash-consistent multi-volume snapshot of the instance every day at
# 03:00 PKT and keeps the last 7. Restore = launch from the newest snapshot (docs/DISASTER_RECOVERY.md).
# Cost: EBS snapshots are incremental; the first one is about the used disk size (~$0.05/GB-month).
variable "name" { type = string }
variable "instance_name_tag" { type = string }

data "aws_iam_policy_document" "dlm_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["dlm.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "dlm" {
  name               = "${var.name}-dlm"
  assume_role_policy = data.aws_iam_policy_document.dlm_assume.json
}

resource "aws_iam_role_policy_attachment" "dlm" {
  role       = aws_iam_role.dlm.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSDataLifecycleManagerServiceRole"
}

resource "aws_dlm_lifecycle_policy" "erp" {
  description        = "${var.name} ERP host daily snapshots keep 7"
  execution_role_arn = aws_iam_role.dlm.arn
  state              = "ENABLED"
  policy_details {
    resource_types = ["INSTANCE"]
    target_tags    = { Name = var.instance_name_tag }
    schedule {
      name      = "daily-0300-pkt"
      copy_tags = true
      create_rule {
        interval      = 24
        interval_unit = "HOURS"
        times         = ["22:00"] # UTC = 03:00 PKT
      }
      retain_rule { count = 7 }
      tags_to_add = { backup = "dlm-daily" }
    }
  }
}

output "policy_id" { value = aws_dlm_lifecycle_policy.erp.id }
