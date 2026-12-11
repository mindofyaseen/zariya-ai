# API Lambda (HTTP API, /api/*) + worker Lambda (Step Functions steps, async photo sync).
# Least privilege: no wildcard actions; tenant data only under tenants/*; secrets only under <name>/tenant/*.
variable "name" { type = string }
variable "zip_path" { type = string }
variable "table_name" { type = string }
variable "table_arn" { type = string }
variable "bucket" { type = string }
variable "bucket_arn" { type = string }
variable "kms_key_arn" { type = string }
variable "tenant_id" { type = string }
variable "models_strong" { type = string }
variable "models_fast" { type = string }
variable "guardrails" { type = map(string) } # user_id, user_version, data_id, data_version, user_arn, data_arn
variable "default_erps" { type = string }
variable "own_business" {
  type    = string
  default = ""
}
variable "front_doors" {
  type        = string
  default     = ""
  description = "name=url,... of every web front door (Amplify primary, CloudFront standby) for the DR status page"
}
variable "log_retention_days" {
  type    = number
  default = 30
}

data "aws_caller_identity" "me" {}
data "aws_region" "r" {}

locals {
  acct              = data.aws_caller_identity.me.account_id
  region            = data.aws_region.r.region
  state_machine_arn = "arn:aws:states:${local.region}:${local.acct}:stateMachine:${var.name}-migration"
  execution_arn     = "arn:aws:states:${local.region}:${local.acct}:execution:${var.name}-migration:*"
  tenant_secrets    = "arn:aws:secretsmanager:${local.region}:${local.acct}:secret:${var.name}/tenant/*"
  env = {
    ZARIYA_TABLE                  = var.table_name
    ZARIYA_BUCKET                 = var.bucket
    ZARIYA_SECRET_PREFIX          = "${var.name}/tenant"
    ZARIYA_DEMO_KEYS_SECRET       = aws_secretsmanager_secret.demo_keys.name
    ZARIYA_MODELS_STRONG          = var.models_strong
    ZARIYA_MODELS_FAST            = var.models_fast
    ZARIYA_GUARDRAIL_USER_ID      = var.guardrails["user_id"]
    ZARIYA_GUARDRAIL_USER_VERSION = var.guardrails["user_version"]
    ZARIYA_GUARDRAIL_DATA_ID      = var.guardrails["data_id"]
    ZARIYA_GUARDRAIL_DATA_VERSION = var.guardrails["data_version"]
    ZARIYA_STATE_MACHINE_ARN      = local.state_machine_arn
    ZARIYA_DEFAULT_ERPS           = var.default_erps
    ZARIYA_OWN_BUSINESS           = var.own_business
    ZARIYA_LLM_CACHE              = "0"
    ZARIYA_DEMO_TENANT            = var.tenant_id
    ZARIYA_DEMO_TENANTS           = "${var.tenant_id},demo-bilal-store,demo-madina-electric"
    ZARIYA_ERP_WRITE_THREADS      = "4"
    ZARIYA_KMS_KEY_ARN            = var.kms_key_arn
    ZARIYA_FRONT_DOORS            = var.front_doors
  }
}

# ---------- demo access key (maps key -> tenant). Rotate by tainting random_password.demo ----------
resource "random_password" "demo" {
  length  = 20
  special = false
}
resource "random_password" "session" { # signs short-lived judge sessions ("Demo shuru karein")
  length  = 48
  special = false
}
resource "aws_secretsmanager_secret" "demo_keys" {
  name       = "${var.name}/platform/demo-keys"
  kms_key_id = var.kms_key_arn
}
resource "random_password" "admin" { # platform admin (Zariya operator) key: all businesses, every read audited
  length  = 32
  special = false
}
resource "aws_secretsmanager_secret_version" "demo_keys" {
  secret_id = aws_secretsmanager_secret.demo_keys.id
  secret_string = jsonencode({
    keys           = { (random_password.demo.result) = var.tenant_id }
    admin_keys     = { (random_password.admin.result) = "platform_admin" }
    session_secret = random_password.session.result
  })
}

# ---------- IAM ----------
data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "common" {
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["arn:aws:logs:${local.region}:${local.acct}:log-group:/aws/lambda/${var.name}-*:*"]
  }
  statement {
    sid       = "Table"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:Query"]
    resources = [var.table_arn]
  }
  statement {
    sid       = "TenantObjects"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${var.bucket_arn}/tenants/*"]
  }
  statement {
    # lets a missing object return NoSuchKey instead of AccessDenied; listing is limited to tenant prefixes
    sid       = "S3ListTenants"
    actions   = ["s3:ListBucket"]
    resources = [var.bucket_arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["tenants/*"]
    }
  }
  statement {
    sid       = "Kms"
    actions   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"]
    resources = [var.kms_key_arn]
  }
  statement {
    sid       = "TenantErpSecrets"
    actions   = ["secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue"] # Put: OAuth refresh-token rotation
    resources = [local.tenant_secrets]
  }
  statement {
    sid       = "Bedrock"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = ["arn:aws:bedrock:*::foundation-model/*", "arn:aws:bedrock:*:${local.acct}:inference-profile/*"]
  }
  statement {
    sid       = "Guardrails"
    actions   = ["bedrock:ApplyGuardrail"]
    resources = [var.guardrails["user_arn"], var.guardrails["data_arn"]]
  }
}

data "aws_iam_policy_document" "api_extra" {
  statement {
    sid       = "DemoKeys"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.demo_keys.arn]
  }
  statement {
    # "Connect your ERP": the owner's credentials go straight into a secret under THIS business's prefix.
    # Values are never read back to the browser; Describe lets us tell "missing" from "incomplete".
    sid       = "TenantErpSecretCreate"
    actions   = ["secretsmanager:CreateSecret", "secretsmanager:DescribeSecret", "secretsmanager:TagResource"]
    resources = [local.tenant_secrets]
  }
  statement {
    sid       = "Workflow"
    actions   = ["states:StartExecution"]
    resources = [local.state_machine_arn]
  }
  statement {
    sid       = "Approval"
    actions   = ["states:SendTaskSuccess", "states:SendTaskFailure"]
    resources = [local.state_machine_arn, local.execution_arn]
  }
  statement {
    sid       = "AsyncPhoto"
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.worker.arn]
  }
  statement { # disaster-recovery status page (read-only describe calls)
    sid       = "DrTable"
    actions   = ["dynamodb:DescribeContinuousBackups", "dynamodb:DescribeTable"]
    resources = [var.table_arn]
  }
  statement {
    sid       = "DrFiles"
    actions   = ["s3:GetBucketVersioning"]
    resources = [var.bucket_arn]
  }
  statement {
    sid       = "DrSnapshots"
    actions   = ["ec2:DescribeSnapshots"] # Describe* has no resource-level permissions
    resources = ["*"]
  }
}

resource "aws_iam_role" "api" {
  name               = "${var.name}-api"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}
resource "aws_iam_role_policy" "api_common" {
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.common.json
}
resource "aws_iam_role_policy" "api_extra" {
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.api_extra.json
}
resource "aws_iam_role" "worker" {
  name               = "${var.name}-worker"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}
resource "aws_iam_role_policy" "worker_common" {
  role   = aws_iam_role.worker.id
  policy = data.aws_iam_policy_document.common.json
}

# ---------- functions ----------
resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${var.name}-api"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}
resource "aws_cloudwatch_log_group" "worker" {
  name              = "/aws/lambda/${var.name}-worker"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

resource "aws_lambda_function" "worker" {
  function_name    = "${var.name}-worker"
  role             = aws_iam_role.worker.arn
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  handler          = "zariya.service.worker.handler"
  filename         = var.zip_path
  source_code_hash = filebase64sha256(var.zip_path)
  memory_size      = 1024
  timeout          = 900
  environment { variables = local.env }
  tracing_config { mode = "Active" }
  depends_on = [aws_cloudwatch_log_group.worker]
}

resource "aws_lambda_function" "api" {
  function_name    = "${var.name}-api"
  role             = aws_iam_role.api.arn
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  handler          = "zariya.service.api.handler"
  filename         = var.zip_path
  source_code_hash = filebase64sha256(var.zip_path)
  memory_size      = 1024
  timeout          = 29
  environment { variables = merge(local.env, { ZARIYA_WORKER_FUNCTION = aws_lambda_function.worker.function_name }) }
  tracing_config { mode = "Active" }
  depends_on = [aws_cloudwatch_log_group.api]
}
resource "aws_iam_role_policy_attachment" "xray_api" {
  role       = aws_iam_role.api.name
  policy_arn = "arn:aws:iam::aws:policy/AWSXRayDaemonWriteAccess"
}
resource "aws_iam_role_policy_attachment" "xray_worker" {
  role       = aws_iam_role.worker.name
  policy_arn = "arn:aws:iam::aws:policy/AWSXRayDaemonWriteAccess"
}

# ---------- HTTP API ----------
resource "aws_apigatewayv2_api" "http" {
  name          = "${var.name}-http"
  protocol_type = "HTTP"
}
resource "aws_cloudwatch_log_group" "access" {
  name              = "/aws/apigateway/${var.name}-http"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}
resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true
  default_route_settings {
    throttling_burst_limit = 50
    throttling_rate_limit  = 20
  }
  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.access.arn
    format = jsonencode({ requestId = "$context.requestId", ip = "$context.identity.sourceIp", method = "$context.httpMethod",
    path = "$context.path", status = "$context.status", latency = "$context.responseLatency", integrationError = "$context.integrationErrorMessage" })
  }
}
resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 30000
}
resource "aws_apigatewayv2_route" "api" {
  api_id    = aws_apigatewayv2_api.http.id
  route_key = "ANY /api/{proxy+}"
  target    = "integrations/${aws_apigatewayv2_integration.api.id}"
}
resource "aws_lambda_permission" "http" {
  statement_id  = "AllowHttpApi"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*/api/*"
}

output "api_endpoint" { value = aws_apigatewayv2_api.http.api_endpoint }
output "api_function" { value = aws_lambda_function.api.function_name }
output "worker_arn" { value = aws_lambda_function.worker.arn }
output "worker_function" { value = aws_lambda_function.worker.function_name }
output "state_machine_arn" { value = local.state_machine_arn }
output "demo_key" {
  value     = random_password.demo.result
  sensitive = true
}
output "admin_key" {
  value     = random_password.admin.result
  sensitive = true
}

# ---------- EventBridge Scheduler: Subah ki report (08:00 PKT) + daily demo reset (04:00 PKT) ----------
data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.acct]
    }
  }
}
resource "aws_iam_role" "scheduler" {
  name               = "${var.name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json
}
resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Sid = "InvokeWorker", Effect = "Allow",
  Action = ["lambda:InvokeFunction"], Resource = [aws_lambda_function.worker.arn] }] })
}
locals {
  schedules = {
    "morning-report" = { cron = "cron(0 8 * * ? *)", action = "morning_report_all" } # every active business
    "demo-reset"     = { cron = "cron(0 4 * * ? *)", action = "demo_reset" }
  }
}
resource "aws_scheduler_schedule" "daily" {
  for_each                     = local.schedules
  name                         = "${var.name}-${each.key}"
  schedule_expression          = each.value.cron
  schedule_expression_timezone = "Asia/Karachi"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_lambda_function.worker.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ action = each.value.action, tenant = "platform" }) # worker fans out to every (demo) business
    retry_policy {
      maximum_retry_attempts = 2
    }
  }
}
