# The API as one Lambda function: dist/lambda.zip from scripts/package_lambda.sh (FastAPI behind
# Mangum, python3.14 on arm64). Build the zip before plan or apply.
locals {
  lambda_name = "${var.name}-api"
  lambda_zip  = "${path.module}/../dist/lambda.zip"
  account     = local.floci ? "000000000000" : local.account_id
  haiku_4_5   = "anthropic.claude-haiku-4-5-20251001-v1:0"
  # The us. cross-region inference profile routes to these regions' foundation models.
  haiku_regions       = ["us-east-1", "us-east-2", "us-west-2"]
  openfga_token_param = "/${var.name}/openfga/preshared-key"
  kb_id               = local.floci ? "none" : one(aws_bedrockagent_knowledge_base.hr[*].id)
}

data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account]
    }
  }
}

resource "aws_iam_role" "api" {
  name               = "${var.name}-api"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

# Least privilege: its own log group, one KB, one model, one parameter. Nothing else.
data "aws_iam_policy_document" "api" {
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.api.arn}:*"]
  }
  statement {
    sid       = "RetrieveFromTheKnowledgeBase"
    actions   = ["bedrock:Retrieve"]
    resources = ["arn:aws:bedrock:${var.region}:${local.account}:knowledge-base/${local.kb_id}"]
  }
  statement {
    sid     = "SummarizeWithHaiku"
    actions = ["bedrock:InvokeModel"]
    resources = concat(
      ["arn:aws:bedrock:${var.region}:${local.account}:inference-profile/us.${local.haiku_4_5}"],
      [for r in local.haiku_regions : "arn:aws:bedrock:${r}::foundation-model/${local.haiku_4_5}"],
    )
  }
  statement {
    sid       = "ReadTheOpenFgaKey"
    actions   = ["ssm:GetParameter"]
    resources = ["arn:aws:ssm:${var.region}:${local.account}:parameter${local.openfga_token_param}"]
  }
  # The OpenFGA key and the environment are encrypted with the data key (kms.tf).
  statement {
    sid       = "DecryptTheOpenFgaKeyAndTheEnvironment"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.data.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com", "lambda.${var.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "api" {
  name   = "${var.name}-api"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.api.json
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${local.lambda_name}"
  retention_in_days = 7
  kms_key_id        = aws_kms_key.data.arn
}

resource "aws_lambda_function" "api" {
  function_name = local.lambda_name
  role          = aws_iam_role.api.arn
  runtime       = "python3.14"
  architectures = ["arm64"]
  handler       = "api.lambda_handler.handler"
  filename      = local.lambda_zip
  # CI validates without building the zip; plan and apply need it (scripts/package_lambda.sh).
  source_code_hash = fileexists(local.lambda_zip) ? filebase64sha256(local.lambda_zip) : null
  memory_size      = 1024
  timeout          = 29                   # API Gateway gives the whole request 30 s
  kms_key_arn      = aws_kms_key.data.arn # the environment, at rest

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.api.name
  }

  environment {
    variables = {
      OPENFGA_API_URL         = local.openfga_api_url
      OPENFGA_STORE_NAME      = "hr-assistant"
      OPENFGA_API_TOKEN_PARAM = local.floci ? "" : local.openfga_token_param
      KB_ID                   = local.kb_id
      CORPUS_DIR              = "/var/task/corpus/docs" # scripts/package_lambda.sh puts it there
      ORG_FILE                = "/var/task/corpus/org.json"
    }
  }

  depends_on = [aws_iam_role_policy.api]
}
