# The PII guardrail (P5): a sensitive-information policy that scripts/pii_scan.py calls through
# ApplyGuardrail on logs, eval artifacts and error messages. No inference call uses it, so it
# adds no latency to a request; errors carry no model text by construction (StructuredOutputError).
# ANONYMIZE, not BLOCK: the scan needs every match, not the first refusal.
# Floci has no Bedrock, so on the floci workspace it has count 0.

locals {
  pii_types = ["NAME", "EMAIL", "PHONE", "ADDRESS", "AGE", "USERNAME", "PASSWORD"]
}

resource "aws_bedrock_guardrail" "pii" {
  count                     = local.kb_count
  name                      = "${var.name}-pii"
  description               = "PII scan of logs, eval artifacts and error messages (synthetic data)"
  blocked_input_messaging   = "Blocked: sensitive information."
  blocked_outputs_messaging = "Blocked: sensitive information."

  sensitive_information_policy_config {
    dynamic "pii_entities_config" {
      for_each = local.pii_types
      content {
        type   = pii_entities_config.value
        action = "ANONYMIZE"
      }
    }
    # Employee ids (e001..e999) are not a built-in PII type; the same pattern is in api.redact.
    regexes_config {
      name        = "employee_id"
      description = "Synthetic employee id"
      pattern     = "\\be\\d{3}\\b"
      action      = "ANONYMIZE"
    }
  }
}

# An immutable version: the scan pins it, never DRAFT.
resource "aws_bedrock_guardrail_version" "pii" {
  count         = local.kb_count
  guardrail_arn = aws_bedrock_guardrail.pii[0].guardrail_arn
  description   = "PII scan v1"
}
