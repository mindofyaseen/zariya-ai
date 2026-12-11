# Single-table DynamoDB design. pk always starts with TENANT#<tenant_id> -> tenant isolation
# is enforced in IAM with dynamodb:LeadingKeys where a function is tenant-scoped.
variable "name" { type = string }
variable "kms_key_arn" { type = string }

resource "aws_dynamodb_table" "main" {
  name         = var.name
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"
  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }
  ttl { # rate-limit counters expire by themselves
    attribute_name = "expires"
    enabled        = true
  }
  point_in_time_recovery { enabled = true }
  server_side_encryption {
    enabled     = true
    kms_key_arn = var.kms_key_arn
  }
  deletion_protection_enabled = true # disaster recovery: the table cannot be deleted by mistake (PITR keeps 35 days)
}

output "table_name" { value = aws_dynamodb_table.main.name }
output "table_arn" { value = aws_dynamodb_table.main.arn }
