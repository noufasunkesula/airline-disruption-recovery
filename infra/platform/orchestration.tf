# Recovery loop (Standard), what-if fan-out (Express, synchronous), the ops event bus and the schedules.

resource "aws_cloudwatch_log_group" "sfn" {
  for_each          = toset(["recovery-loop", "whatif"])
  name              = "/aws/vendedlogs/states/${local.name}-${each.key}"
  retention_in_days = 3
  kms_key_id        = aws_kms_key.irops.arn
}

data "aws_iam_policy_document" "sfn_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "sfn" {
  name               = "${local.name}-sfn"
  assume_role_policy = data.aws_iam_policy_document.sfn_trust.json
}

resource "aws_iam_role_policy" "sfn" {
  role = aws_iam_role.sfn.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "lambda:InvokeFunction", Resource = [for k in ["tick", "solve_aircraft", "solve_crew", "commit", "publish", "halt", "whatif"] : aws_lambda_function.fn[k].arn] },
      { Effect = "Allow", Action = ["logs:CreateLogDelivery", "logs:GetLogDelivery", "logs:UpdateLogDelivery", "logs:DeleteLogDelivery",
      "logs:ListLogDeliveries", "logs:PutResourcePolicy", "logs:DescribeResourcePolicies", "logs:DescribeLogGroups"], Resource = "*" },
      { Effect = "Allow", Action = ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"], Resource = "*" },
      { Effect = "Allow", Action = ["kms:GenerateDataKey", "kms:Decrypt"], Resource = aws_kms_key.irops.arn },
    ]
  })
}

locals {
  invoke = { for k in ["tick", "solve_aircraft", "solve_crew", "commit", "publish", "halt", "whatif"] : k => {
    Type      = "Task", Resource = "arn:aws:states:::lambda:invoke"
    Arguments = { FunctionName = aws_lambda_function.fn[k].arn, Payload = "{% $states.input %}" }
    Output    = "{% $states.result.Payload %}"
    Retry     = [{ ErrorEquals = ["Lambda.ServiceException", "Lambda.TooManyRequestsException", "Lambda.SdkClientException"], IntervalSeconds = 3, MaxAttempts = 3, BackoffRate = 2 }]
  } }
  to_halt = [{ ErrorEquals = ["States.ALL"], Next = "Halt", Output = "{% $merge([$states.input, {'error': $states.errorOutput}]) %}" }]
}

resource "aws_sfn_state_machine" "recovery" {
  name     = "${local.name}-recovery-loop"
  role_arn = aws_iam_role.sfn.arn
  type     = "STANDARD"

  definition = jsonencode({
    Comment       = "One operating hour: aircraft MILP <-> crew CP-SAT (feedback cuts), plan guard, publish, advance the twin"
    QueryLanguage = "JSONata"
    StartAt       = "Tick"
    States = {
      Tick = merge(local.invoke["tick"], { Next = "LeaseHeld" })
      LeaseHeld = {
        Type    = "Choice"
        Choices = [{ Condition = "{% $states.input.skip = true %}", Next = "Skipped" }]
        Default = "SolveAircraft"
      }
      Skipped       = { Type = "Succeed" }
      SolveAircraft = merge(local.invoke["solve_aircraft"], { Catch = local.to_halt, Next = "SolveCrew" })
      SolveCrew     = merge(local.invoke["solve_crew"], { Catch = local.to_halt, Next = "AnotherRound" })
      AnotherRound = {
        Type    = "Choice"
        Choices = [{ Condition = "{% $states.input.again = true %}", Next = "SolveAircraft" }]
        Default = "PlanGuard"
      }
      PlanGuard = merge(local.invoke["commit"], { Catch = local.to_halt, Next = "GuardApproved" })
      GuardApproved = {
        Type    = "Choice"
        Choices = [{ Condition = "{% $states.input.guard_ok = true %}", Next = "PublishAndAdvance" }]
        Default = "Halt"
      }
      PublishAndAdvance = merge(local.invoke["publish"], { Catch = local.to_halt, End = true })
      Halt              = merge(local.invoke["halt"], { End = true })
    }
  })

  logging_configuration {
    log_destination        = "${aws_cloudwatch_log_group.sfn["recovery-loop"].arn}:*"
    include_execution_data = true
    level                  = "ALL"
  }
  tracing_configuration { enabled = true }
  encryption_configuration {
    type                              = "CUSTOMER_MANAGED_KMS_KEY"
    kms_key_id                        = aws_kms_key.irops.arn
    kms_data_key_reuse_period_seconds = 300
  }
}

resource "aws_sfn_state_machine" "whatif" {
  name     = "${local.name}-whatif"
  role_arn = aws_iam_role.sfn.arn
  type     = "EXPRESS"

  definition = jsonencode({
    Comment       = "Fan out what-if scenarios in parallel from the live state"
    QueryLanguage = "JSONata"
    StartAt       = "Scenarios"
    States = {
      Scenarios = {
        Type           = "Map"
        Items          = "{% $states.input.scenarios %}"
        MaxConcurrency = 4
        ItemProcessor = {
          ProcessorConfig = { Mode = "INLINE" }
          StartAt         = "Replan"
          States = {
            Replan = {
              Type      = "Task", Resource = "arn:aws:states:::lambda:invoke"
              Arguments = { FunctionName = aws_lambda_function.fn["whatif"].arn, Payload = { scenario = "{% $states.input %}" } }
              Output    = "{% $states.result.Payload %}"
              End       = true
            }
          }
        }
        Output = "{% {'scenarios': $states.result} %}"
        End    = true
      }
    }
  })

  logging_configuration {
    log_destination        = "${aws_cloudwatch_log_group.sfn["whatif"].arn}:*"
    include_execution_data = true
    level                  = "ERROR"
  }
  tracing_configuration { enabled = true }
  encryption_configuration {
    type                              = "CUSTOMER_MANAGED_KMS_KEY"
    kms_key_id                        = aws_kms_key.irops.arn
    kms_data_key_reuse_period_seconds = 300
  }
}

# --- Ops event bus: ATC advisories in, plan/halt notifications out.
resource "aws_cloudwatch_event_bus" "ops" {
  name               = "${local.name}-ops"
  kms_key_identifier = aws_kms_key.irops.arn
}

resource "aws_cloudwatch_event_rule" "advisory" {
  name           = "${local.name}-atc-advisory"
  event_bus_name = aws_cloudwatch_event_bus.ops.name
  event_pattern  = jsonencode({ source = ["irops.atc"], "detail-type" = ["AtcAdvisory"] })
}

resource "aws_cloudwatch_event_target" "advisory" {
  rule           = aws_cloudwatch_event_rule.advisory.name
  event_bus_name = aws_cloudwatch_event_bus.ops.name
  arn            = aws_lambda_function.fn["advisory"].arn
  retry_policy {
    maximum_retry_attempts       = 4
    maximum_event_age_in_seconds = 3600
  }
  dead_letter_config { arn = aws_sqs_queue.review_dlq.arn }
}

resource "aws_lambda_permission" "advisory" {
  statement_id  = "AllowOpsBus"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fn["advisory"].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.advisory.arn
}

resource "aws_sqs_queue_policy" "dlq" {
  queue_url = aws_sqs_queue.review_dlq.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect   = "Allow", Principal = { Service = "events.amazonaws.com" }, Action = "sqs:SendMessage",
    Resource = aws_sqs_queue.review_dlq.arn, Condition = { ArnEquals = { "aws:SourceArn" = aws_cloudwatch_event_rule.advisory.arn } }
  }] })
}

# --- Schedules: each loop execution is one twin hour; the feed publishes that hour's advisories first.
data "aws_iam_policy_document" "scheduler_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${local.name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_trust.json
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = "states:StartExecution", Resource = aws_sfn_state_machine.recovery.arn },
    { Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.fn["feed"].arn },
  ] })
}

resource "aws_scheduler_schedule" "loop" {
  name                = "${local.name}-recovery-loop"
  schedule_expression = "rate(${var.loop_every_minutes} minutes)"
  state               = var.loop_enabled ? "ENABLED" : "DISABLED"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_sfn_state_machine.recovery.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ trigger = "schedule" })
    retry_policy { maximum_retry_attempts = 0 }
  }
}

resource "aws_scheduler_schedule" "feed" {
  name                = "${local.name}-atc-feed"
  schedule_expression = "rate(${var.loop_every_minutes} minutes)"
  state               = var.loop_enabled ? "ENABLED" : "DISABLED"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_lambda_function.fn["feed"].arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ trigger = "schedule" })
    retry_policy { maximum_retry_attempts = 0 }
  }
}
