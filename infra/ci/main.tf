# The role that the on-demand eval workflow (.github/workflows/evals-live.yml) assumes through
# GitHub's OIDC provider: no stored AWS keys. A separate root from infra/, so `make destroy`
# leaves it in place. It may call three models and nothing else.

data "aws_caller_identity" "current" {}

locals {
  account = data.aws_caller_identity.current.account_id
  oidc    = "token.actions.githubusercontent.com"
  # The judge, the red team's attacker and grader (Sonnet 4.6); the summarizer (Haiku 4.5).
  # Each through its US inference profile, which routes to these three regions.
  profiles = ["anthropic.claude-sonnet-4-6", "anthropic.claude-haiku-4-5-20251001-v1:0"]
  regions  = ["us-east-1", "us-east-2", "us-west-2"]
  # New red-team questions are embedded on demand (evals/local_kb.py).
  titan_v2 = "amazon.titan-embed-text-v2:0"
}

# GitHub's certificate is checked against AWS's trusted CAs, so no thumbprint.
resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://${local.oidc}"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_policy_document" "trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc}:aud"
      values   = ["sts.amazonaws.com"]
    }
    # Only a job in the protected environment, which only the workflow_dispatch job names.
    # Pull requests, forks and other workflows get a different subject.
    condition {
      test     = "StringEquals"
      variable = "${local.oidc}:sub"
      values   = ["repo:${var.repository}:environment:${var.environment}"]
    }
  }
}

resource "aws_iam_role" "evals" {
  name                 = "pa-hr-evals-ci"
  assume_role_policy   = data.aws_iam_policy_document.trust.json
  max_session_duration = 3600
}

data "aws_iam_policy_document" "evals" {
  statement {
    sid       = "InvokeThroughTheInferenceProfiles"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = [for p in local.profiles : "arn:aws:bedrock:${var.region}:${local.account}:inference-profile/us.${p}"]
  }
  statement {
    sid       = "TheModelsBehindTheProfilesOnly"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = flatten([for p in local.profiles : [for r in local.regions : "arn:aws:bedrock:${r}::foundation-model/${p}"]])
    condition {
      test     = "StringLike"
      variable = "bedrock:InferenceProfileArn"
      values   = [for p in local.profiles : "arn:aws:bedrock:${var.region}:${local.account}:inference-profile/us.${p}"]
    }
  }
  statement {
    sid       = "EmbedWithTitan"
    actions   = ["bedrock:InvokeModel"]
    resources = ["arn:aws:bedrock:${var.region}::foundation-model/${local.titan_v2}"]
  }
}

resource "aws_iam_role_policy" "evals" {
  name   = "bedrock-evals"
  role   = aws_iam_role.evals.id
  policy = data.aws_iam_policy_document.evals.json
}

output "role_arn" {
  description = "Set as the `evals` environment's AWS_ROLE_ARN variable."
  value       = aws_iam_role.evals.arn
}
