# Engine Lambdas: one ARM64 image, one handler each, least-privilege roles (loop vs. read side).

locals {
  functions = {
    tick           = { memory = 1024, timeout = 60, role = "loop" }
    solve_aircraft = { memory = 4096, timeout = 300, role = "loop" }
    solve_crew     = { memory = 3008, timeout = 180, role = "loop" }
    commit         = { memory = 3008, timeout = 180, role = "loop" }
    publish        = { memory = 3008, timeout = 180, role = "loop" }
    halt           = { memory = 512, timeout = 60, role = "loop" }
    feed           = { memory = 2048, timeout = 120, role = "loop" }
    advisory       = { memory = 2048, timeout = 120, role = "loop" }
    whatif         = { memory = 4096, timeout = 240, role = "read" }
    api            = { memory = 1024, timeout = 29, role = "read" }
  }
  log_arns = [for k, _ in local.functions : "${aws_cloudwatch_log_group.fn[k].arn}:*"]
}

data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "fn" {
  for_each           = toset(["loop", "read"])
  name               = "${local.name}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "common" {
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = local.log_arns
  }
  statement {
    sid       = "Kms"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.irops.arn]
  }
  statement {
    sid       = "Tracing"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }
  statement {
    sid       = "Metrics"
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["IROPS"]
    }
  }
}

# The loop can write the twin, the ledger and the board; the read side can only read them.
data "aws_iam_policy_document" "loop" {
  source_policy_documents = [data.aws_iam_policy_document.common.json]
  statement {
    sid       = "TwinReadWrite"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${aws_s3_bucket.data.arn}/twin/*", "${aws_s3_bucket.data.arn}/runs/*", "${aws_s3_bucket.data.arn}/ledger/*", "${aws_s3_bucket.data.arn}/board/*"]
  }
  statement {
    sid       = "OpsTable"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem", "dynamodb:Query", "dynamodb:BatchWriteItem"]
    resources = [aws_dynamodb_table.ops.arn]
  }
  statement {
    sid       = "Events"
    actions   = ["events:PutEvents"]
    resources = [aws_cloudwatch_event_bus.ops.arn]
  }
  statement {
    sid       = "ReviewQueue"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.review.arn]
  }
}

data "aws_iam_policy_document" "read" {
  source_policy_documents = [data.aws_iam_policy_document.common.json]
  statement {
    sid       = "TwinRead"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.data.arn}/twin/*", "${aws_s3_bucket.data.arn}/board/*", "${aws_s3_bucket.data.arn}/ledger/*"]
  }
  statement {
    sid       = "OpsTableRead"
    actions   = ["dynamodb:GetItem", "dynamodb:Query"]
    resources = [aws_dynamodb_table.ops.arn]
  }
  statement {
    sid       = "WhatIf"
    actions   = ["states:StartSyncExecution"]
    resources = ["arn:aws:states:${data.aws_region.current.region}:${local.acct}:stateMachine:${local.name}-whatif"]
  }
}

resource "aws_iam_role_policy" "loop" {
  role   = aws_iam_role.fn["loop"].id
  policy = data.aws_iam_policy_document.loop.json
}

resource "aws_iam_role_policy" "read" {
  role   = aws_iam_role.fn["read"].id
  policy = data.aws_iam_policy_document.read.json
}

resource "aws_cloudwatch_log_group" "fn" {
  for_each          = local.functions
  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = 3
  kms_key_id        = aws_kms_key.irops.arn
}

resource "aws_lambda_function" "fn" {
  for_each      = local.functions
  function_name = "${local.name}-${each.key}"
  role          = aws_iam_role.fn[each.value.role].arn
  package_type  = "Image"
  image_uri     = var.image_uri
  architectures = ["arm64"]
  memory_size   = each.value.memory
  timeout       = each.value.timeout
  kms_key_arn   = aws_kms_key.irops.arn

  ephemeral_storage { size = 1024 }

  image_config {
    command = ["services.handlers.${each.key}"]
  }

  environment {
    variables = {
      STATE_TABLE       = aws_dynamodb_table.ops.name
      DATA_BUCKET       = aws_s3_bucket.data.bucket
      EVENT_BUS         = aws_cloudwatch_event_bus.ops.name
      REVIEW_QUEUE_URL  = aws_sqs_queue.review.url
      COPILOT_MODEL     = var.copilot_model
      GUARDRAIL_ID      = aws_bedrock_guardrail.ops.guardrail_id
      GUARDRAIL_VERSION = aws_bedrock_guardrail_version.ops.version
      WHATIF_SFN_ARN    = "arn:aws:states:${data.aws_region.current.region}:${local.acct}:stateMachine:${local.name}-whatif"
    }
  }

  tracing_config { mode = "Active" }
  depends_on = [aws_cloudwatch_log_group.fn, aws_iam_role_policy.loop, aws_iam_role_policy.read]
}
