# Operations-control dashboard and the alarms that page a duty manager.

locals {
  m = { region = data.aws_region.current.region, period = 300 }
}

resource "aws_cloudwatch_metric_alarm" "guard_rejected" {
  alarm_name          = "${local.name}-plan-guard-rejected"
  alarm_description   = "The plan guard rejected a recovery plan: the twin did not advance (systemic fault)"
  namespace           = "IROPS"
  metric_name         = "GuardApproved"
  statistic           = "Minimum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_metric_alarm" "uncovered" {
  alarm_name          = "${local.name}-uncovered-flights"
  alarm_description   = "More than 25 flights in the horizon have no legal crew after the feedback loop"
  namespace           = "IROPS"
  metric_name         = "UncoveredFlights"
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 2
  threshold           = 25
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_metric_alarm" "solver_slow" {
  alarm_name          = "${local.name}-aircraft-solver-slow"
  alarm_description   = "Aircraft MILP p95 above 60 s: the plan is at risk of being late for the hour"
  namespace           = "IROPS"
  metric_name         = "SolveSecondsAircraft"
  extended_statistic  = "p95"
  period              = 900
  evaluation_periods  = 1
  threshold           = 60
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_metric_alarm" "loop_failed" {
  alarm_name          = "${local.name}-recovery-loop-failed"
  namespace           = "AWS/States"
  metric_name         = "ExecutionsFailed"
  dimensions          = { StateMachineArn = aws_sfn_state_machine.recovery.arn }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_metric_alarm" "advisory_review" {
  alarm_name          = "${local.name}-advisories-awaiting-review"
  alarm_description   = "Advisories rejected by the validator or the guardrail are waiting for a human"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.review.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_dashboard" "occ" {
  dashboard_name = "${local.name}-ops-control"
  dashboard_body = jsonencode({
    widgets = [
      { type = "metric", x = 0, y = 0, width = 8, height = 6, properties = merge(local.m, {
      title = "Flights cancelled (cumulative)", stat = "Maximum", metrics = [["IROPS", "Cancelled"]] }) },
      { type = "metric", x = 8, y = 0, width = 8, height = 6, properties = merge(local.m, {
      title = "Flights flown per twin hour", stat = "Sum", metrics = [["IROPS", "FlightsFlownThisHour"]] }) },
      { type = "metric", x = 16, y = 0, width = 8, height = 6, properties = merge(local.m, {
      title = "Cancel rate to date", stat = "Maximum", metrics = [["IROPS", "CancelRateToDate"]] }) },
      { type = "metric", x = 0, y = 6, width = 8, height = 6, properties = merge(local.m, {
        title = "Solver seconds (aircraft MILP / crew CP-SAT)", stat = "Maximum",
      metrics = [["IROPS", "SolveSecondsAircraft"], ["IROPS", "SolveSecondsCrew"]] }) },
      { type = "metric", x = 8, y = 6, width = 8, height = 6, properties = merge(local.m, {
        title = "Uncovered flights / aircraft out of position", stat = "Maximum",
      metrics = [["IROPS", "UncoveredFlights"], ["IROPS", "AircraftShortfall"]] }) },
      { type = "metric", x = 16, y = 6, width = 8, height = 6, properties = merge(local.m, {
        title = "Plan guard (1 = approved) / violations held", stat = "Minimum",
      metrics = [["IROPS", "GuardApproved"], ["IROPS", "GuardViolations", { stat = "Sum" }]] }) },
      { type = "metric", x = 0, y = 12, width = 12, height = 6, properties = merge(local.m, {
        title = "ATC advisories: applied vs. sent to human review", stat = "Sum",
      metrics = [["IROPS", "AdvisoriesApplied"], ["IROPS", "AdvisoriesToReview"]] }) },
      { type = "metric", x = 12, y = 12, width = 12, height = 6, properties = merge(local.m, {
        title = "Recovery loop executions", stat = "Sum",
        metrics = [["AWS/States", "ExecutionsSucceeded", "StateMachineArn", aws_sfn_state_machine.recovery.arn],
      ["AWS/States", "ExecutionsFailed", "StateMachineArn", aws_sfn_state_machine.recovery.arn]] }) },
    ]
  })
}

output "recovery_state_machine_arn" { value = aws_sfn_state_machine.recovery.arn }
output "whatif_state_machine_arn" { value = aws_sfn_state_machine.whatif.arn }
output "data_bucket" { value = aws_s3_bucket.data.bucket }
output "ops_table" { value = aws_dynamodb_table.ops.name }
output "event_bus" { value = aws_cloudwatch_event_bus.ops.name }
output "dashboard_url" {
  value = "https://${data.aws_region.current.region}.console.aws.amazon.com/cloudwatch/home#dashboards/dashboard/${aws_cloudwatch_dashboard.occ.dashboard_name}"
}
