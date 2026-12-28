# Ops API: HTTP API with IAM (SigV4) authorisation on every route. No public, unauthenticated surface.

resource "aws_apigatewayv2_api" "ops" {
  name          = "${local.name}-ops-api"
  protocol_type = "HTTP"
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/apigateway/${local.name}-ops-api"
  retention_in_days = 3
  kms_key_id        = aws_kms_key.irops.arn
}

resource "aws_apigatewayv2_stage" "live" {
  api_id      = aws_apigatewayv2_api.ops.id
  name        = "$default"
  auto_deploy = true
  default_route_settings {
    throttling_burst_limit = 10
    throttling_rate_limit  = 5
  }
  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.api.arn
    format = jsonencode({ requestId = "$context.requestId", route = "$context.routeKey", status = "$context.status",
    caller = "$context.identity.userArn", latency = "$context.integrationLatency" })
  }
}

resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.ops.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.fn["api"].invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "r" {
  for_each           = toset(["GET /kpis", "GET /board", "GET /flights/{flight_no}", "POST /copilot"])
  api_id             = aws_apigatewayv2_api.ops.id
  route_key          = each.key
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type = "AWS_IAM"
}

resource "aws_lambda_permission" "api" {
  statement_id  = "AllowHttpApi"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fn["api"].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.ops.execution_arn}/*/*"
}

output "api_url" { value = aws_apigatewayv2_api.ops.api_endpoint }
