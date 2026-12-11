# Two Bedrock Guardrails:
#  - user: on user-facing calls (Ask answers, router). Harmful content, prompt attacks, AWS keys/card numbers.
#  - data: on extraction calls over chats/Excel/photos. That content is DATA, never instructions:
#          prompt-attack detection on input; content filters LOW so ordinary shop talk is not blocked.
variable "name" { type = string }
variable "kms_key_arn" { type = string }

locals {
  harm = ["HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT"]
}

resource "aws_bedrock_guardrail" "user" {
  name                      = "${var.name}-user"
  description               = "Zariya user-facing guardrail"
  blocked_input_messaging   = "Maaf kijiye, main is sawal ka jawab nahi de sakta. Main sirf aap ke karobar (sales, udhaar, stock) ke bare mein madad karta hoon."
  blocked_outputs_messaging = "Maaf kijiye, yeh jawab dikhaya nahi ja sakta."
  kms_key_arn               = var.kms_key_arn

  content_policy_config {
    dynamic "filters_config" {
      for_each = local.harm
      content {
        type            = filters_config.value
        input_strength  = "HIGH"
        output_strength = "HIGH"
      }
    }
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "HIGH"
      output_strength = "NONE"
    }
  }
  topic_policy_config {
    topics_config {
      name       = "investment_advice"
      type       = "DENY"
      definition = "Recommendations to buy or sell stocks, crypto, prize bonds or other investments, or personal financial planning advice."
      examples   = ["Kya mujhe crypto mein paisa lagana chahiye?", "Which shares should I buy?"]
    }
  }
  sensitive_information_policy_config {
    pii_entities_config {
      type   = "AWS_SECRET_KEY"
      action = "BLOCK"
    }
    pii_entities_config {
      type   = "AWS_ACCESS_KEY"
      action = "BLOCK"
    }
    pii_entities_config {
      type   = "CREDIT_DEBIT_CARD_NUMBER"
      action = "ANONYMIZE"
    }
    pii_entities_config {
      type   = "PASSWORD"
      action = "ANONYMIZE"
    }
  }
}

resource "aws_bedrock_guardrail" "data" {
  name                      = "${var.name}-data"
  description               = "Zariya extraction guardrail (chat/Excel/photo content is data)"
  blocked_input_messaging   = "Input blocked by data guardrail."
  blocked_outputs_messaging = "Output blocked by data guardrail."
  kms_key_arn               = var.kms_key_arn

  content_policy_config {
    dynamic "filters_config" {
      for_each = local.harm
      content {
        type            = filters_config.value
        input_strength  = "LOW"
        output_strength = "LOW"
      }
    }
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "MEDIUM"
      output_strength = "NONE"
    }
  }
  sensitive_information_policy_config {
    pii_entities_config {
      type   = "AWS_SECRET_KEY"
      action = "BLOCK"
    }
    pii_entities_config {
      type   = "CREDIT_DEBIT_CARD_NUMBER"
      action = "ANONYMIZE"
    }
  }
}

resource "aws_bedrock_guardrail_version" "user" {
  guardrail_arn = aws_bedrock_guardrail.user.guardrail_arn
  description   = "v1"
}
resource "aws_bedrock_guardrail_version" "data" {
  guardrail_arn = aws_bedrock_guardrail.data.guardrail_arn
  description   = "v1"
}

output "user_guardrail_id" { value = aws_bedrock_guardrail.user.guardrail_id }
output "user_guardrail_version" { value = aws_bedrock_guardrail_version.user.version }
output "user_guardrail_arn" { value = aws_bedrock_guardrail.user.guardrail_arn }
output "data_guardrail_id" { value = aws_bedrock_guardrail.data.guardrail_id }
output "data_guardrail_version" { value = aws_bedrock_guardrail_version.data.version }
output "data_guardrail_arn" { value = aws_bedrock_guardrail.data.guardrail_arn }
