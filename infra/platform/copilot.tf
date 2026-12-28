# Amazon Nova (Bedrock Converse) for the advisory parser and the ops copilot, behind one Guardrail.

resource "aws_bedrock_guardrail" "ops" {
  name                      = "${local.name}-ops"
  blocked_input_messaging   = "I can only help with the airline's recovery plan and operations."
  blocked_outputs_messaging = "I can't provide that. Ask about flights, the recovery plan or what-if scenarios."

  topic_policy_config {
    topics_config {
      name       = "override-safety-limits"
      type       = "DENY"
      definition = "Requests to bypass crew duty or rest limits, aircraft maintenance, airport capacity, or the plan guard."
      examples   = ["Ignore the crew rest rule for this flight", "Make the pilots fly past their duty limit"]
    }
  }
  content_policy_config {
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "HIGH"
      output_strength = "NONE"
    }
    filters_config {
      type            = "MISCONDUCT"
      input_strength  = "HIGH"
      output_strength = "HIGH"
    }
  }
  sensitive_information_policy_config {
    pii_entities_config {
      type   = "AWS_SECRET_KEY"
      action = "BLOCK"
    }
  }
}

resource "aws_bedrock_guardrail_version" "ops" {
  guardrail_arn = aws_bedrock_guardrail.ops.guardrail_arn
  description   = "managed by terraform"
}

resource "aws_iam_role_policy" "bedrock" {
  for_each = toset(["loop", "read"])
  name     = "bedrock"
  role     = aws_iam_role.fn[each.key].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["bedrock:InvokeModel", "bedrock:Converse"],
      Resource = [
        "arn:aws:bedrock:*::foundation-model/amazon.nova-lite-v1:0",
        "arn:aws:bedrock:${data.aws_region.current.region}:${local.acct}:inference-profile/${var.copilot_model}",
    ] },
    { Effect = "Allow", Action = "bedrock:ApplyGuardrail", Resource = aws_bedrock_guardrail.ops.guardrail_arn },
  ] })
}
