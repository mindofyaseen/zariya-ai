# Alarms and a dashboard for the app. (No budget alarm: owner's decision.)
variable "name" { type = string }
variable "api_function" { type = string }
variable "worker_function" { type = string }
variable "state_machine_arn" { type = string }

resource "aws_cloudwatch_metric_alarm" "lambda_errors" {
  for_each            = { api = var.api_function, worker = var.worker_function }
  alarm_name          = "${var.name}-${each.key}-errors"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = each.value }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 3
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}
resource "aws_cloudwatch_metric_alarm" "migration_failed" {
  alarm_name          = "${var.name}-migration-failed"
  namespace           = "AWS/States"
  metric_name         = "ExecutionsFailed"
  dimensions          = { StateMachineArn = var.state_machine_arn }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}
resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = var.name
  dashboard_body = jsonencode({ widgets = [
    { type = "metric", x = 0, y = 0, width = 12, height = 6, properties = { title = "API latency (p95, ms)", region = "us-east-1", stat = "p95", period = 300,
    metrics = [["AWS/Lambda", "Duration", "FunctionName", var.api_function]] } },
    { type = "metric", x = 12, y = 0, width = 12, height = 6, properties = { title = "Errors", region = "us-east-1", stat = "Sum", period = 300,
    metrics = [["AWS/Lambda", "Errors", "FunctionName", var.api_function], ["AWS/Lambda", "Errors", "FunctionName", var.worker_function]] } },
    { type = "metric", x = 0, y = 6, width = 12, height = 6, properties = { title = "Migrations", region = "us-east-1", stat = "Sum", period = 3600,
    metrics = [["AWS/States", "ExecutionsSucceeded", "StateMachineArn", var.state_machine_arn], ["AWS/States", "ExecutionsFailed", "StateMachineArn", var.state_machine_arn]] } },
    { type = "metric", x = 12, y = 6, width = 12, height = 6, properties = { title = "Bedrock invocations", region = "us-east-1", stat = "Sum", period = 3600,
    metrics = [["AWS/Bedrock", "Invocations"]] } }
  ] })
}
