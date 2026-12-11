# Migration workflow: parse -> wait for human approval (task token) -> execute per ERP (Map) -> finalize.
# The ERP write step re-checks that the approved plan hash equals the planned hash.
variable "name" { type = string }
variable "worker_arn" { type = string }
variable "kms_key_arn" { type = string }

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
  }
}
data "aws_iam_policy_document" "sfn" {
  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [var.worker_arn, "${var.worker_arn}:*"]
  }
  statement {
    actions = ["logs:CreateLogDelivery", "logs:GetLogDelivery", "logs:UpdateLogDelivery", "logs:DeleteLogDelivery", "logs:ListLogDeliveries",
    "logs:PutResourcePolicy", "logs:DescribeResourcePolicies", "logs:DescribeLogGroups"]
    resources = ["*"] # these log-delivery APIs do not support resource-level permissions
  }
  statement {
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"]
    resources = ["*"] # X-Ray APIs do not support resource-level permissions
  }
}
resource "aws_iam_role" "sfn" {
  name               = "${var.name}-sfn"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}
resource "aws_iam_role_policy" "sfn" {
  role   = aws_iam_role.sfn.id
  policy = data.aws_iam_policy_document.sfn.json
}
resource "aws_cloudwatch_log_group" "sfn" {
  name              = "/aws/vendedlogs/states/${var.name}-migration"
  retention_in_days = 30
  kms_key_id        = var.kms_key_arn
}

locals {
  retry = [{ ErrorEquals = ["Lambda.ServiceException", "Lambda.AWSLambdaException", "Lambda.SdkClientException", "Lambda.TooManyRequestsException"],
  IntervalSeconds = 2, MaxAttempts = 3, BackoffRate = 2 }]
  fail_catch = [{ ErrorEquals = ["States.ALL"], ResultPath = "$.error", Next = "MarkFailed" }]
  definition = {
    Comment = "Zariya migration with human approval"
    StartAt = "Parse"
    States = {
      Parse = {
        Type       = "Task", Resource = "arn:aws:states:::lambda:invoke", ResultPath = "$.parse", ResultSelector = { "plan_hash.$" = "$.Payload.plan_hash" }
        Parameters = { FunctionName = var.worker_arn, Payload = { action = "parse", "tenant.$" = "$.tenant", "job_id.$" = "$.job_id" } }
        Retry      = local.retry, Catch = local.fail_catch, Next = "AwaitApproval"
      }
      AwaitApproval = {
        Type       = "Task", Resource = "arn:aws:states:::lambda:invoke.waitForTaskToken", ResultPath = "$.approval", TimeoutSeconds = 604800
        Parameters = { FunctionName = var.worker_arn, Payload = { action = "await_approval", "tenant.$" = "$.tenant", "job_id.$" = "$.job_id", "token.$" = "$$.Task.Token" } }
        Retry      = local.retry
        Catch = [{ ErrorEquals = ["Rejected"], Next = "Rejected" },
        { ErrorEquals = ["States.ALL"], ResultPath = "$.error", Next = "MarkFailed" }]
        Next = "Execute"
      }
      Execute = {
        Type         = "Map", ItemsPath = "$.erps", MaxConcurrency = 4, ResultPath = "$.results"
        ItemSelector = { "tenant.$" = "$.tenant", "job_id.$" = "$.job_id", "erp.$" = "$$.Map.Item.Value", chunk = 0, done_ops = 0 }
        ItemProcessor = {
          ProcessorConfig = { Mode = "INLINE" }
          StartAt         = "WriteToErp"
          States = {
            # one time-boxed chunk of ERP writes; resumable (already-written records are skipped)
            WriteToErp = {
              Type       = "Task", Resource = "arn:aws:states:::lambda:invoke", OutputPath = "$.Payload", Next = "MoreToWrite"
              Parameters = { FunctionName = var.worker_arn, Payload = { action = "execute", "tenant.$" = "$.tenant", "job_id.$" = "$.job_id", "erp.$" = "$.erp", "chunk.$" = "$.chunk", "done_ops.$" = "$.done_ops" } }
              Retry      = local.retry
            }
            MoreToWrite = {
              Type    = "Choice"
              Choices = [{ And = [{ Variable = "$.done", BooleanEquals = false }, { Variable = "$.chunk", NumericLessThan = 40 }], Next = "WriteToErp" }]
              Default = "ErpDone"
            }
            ErpDone = { Type = "Succeed" }
          }
        }
        Catch = local.fail_catch, Next = "Finalize"
      }
      Finalize = {
        Type       = "Task", Resource = "arn:aws:states:::lambda:invoke", OutputPath = "$.Payload", End = true
        Parameters = { FunctionName = var.worker_arn, Payload = { action = "finalize", "tenant.$" = "$.tenant", "job_id.$" = "$.job_id", "results.$" = "$.results" } }
        Retry      = local.retry
      }
      Rejected = { Type = "Succeed" }
      MarkFailed = {
        Type       = "Task", Resource = "arn:aws:states:::lambda:invoke", Next = "Failed"
        Parameters = { FunctionName = var.worker_arn, Payload = { action = "fail", "tenant.$" = "$.tenant", "job_id.$" = "$.job_id", "error.$" = "$.error.Cause" } }
      }
      Failed = { Type = "Fail", Error = "MigrationFailed" }
    }
  }
}

resource "aws_sfn_state_machine" "migration" {
  name       = "${var.name}-migration"
  role_arn   = aws_iam_role.sfn.arn
  definition = jsonencode(local.definition)
  logging_configuration {
    log_destination        = "${aws_cloudwatch_log_group.sfn.arn}:*"
    include_execution_data = false # job payloads stay out of logs
    level                  = "ERROR"
  }
  tracing_configuration { enabled = true }
}

output "state_machine_arn" { value = aws_sfn_state_machine.migration.arn }
output "state_machine_name" { value = aws_sfn_state_machine.migration.name }
