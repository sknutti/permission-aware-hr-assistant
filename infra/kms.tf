# One customer managed key for the data at rest that this config controls: both log groups, the
# OpenFGA key in SSM, the Lambda's environment, the chunk and page buckets, and the vector bucket.
# The key policy is a second access control beside IAM: each service may use the key only for
# its own resources here. Each statement follows the service's own documentation (cited).
#
# Not covered: Cognito, Lightsail and the guardrail's configuration keep AWS-owned keys.
# `make destroy` schedules the key for deletion after 7 days (the minimum); until then it is
# disabled and can be restored.

locals {
  kms_logs_arns = [
    "arn:aws:logs:${var.region}:${local.account}:log-group:/aws/lambda/${local.lambda_name}",
    "arn:aws:logs:${var.region}:${local.account}:log-group:/aws/apigateway/${var.name}-api",
  ]
}

data "aws_iam_policy_document" "kms" {
  # Without the account statement, IAM policies cannot grant use of the key, and a mistake in
  # this policy could leave a key nobody can manage.
  statement {
    sid       = "AccountAdministersTheKey"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${local.account}:root"]
    }
  }

  # CloudWatch Logs: docs.aws.amazon.com/AmazonCloudWatch/latest/logs/encrypt-log-data-kms.html
  statement {
    sid = "CloudWatchLogsForTheTwoLogGroups"
    actions = [
      "kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*",
    ]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["logs.${var.region}.amazonaws.com"]
    }
    condition {
      test     = "ArnEquals"
      variable = "kms:EncryptionContext:aws:logs:arn"
      values   = local.kms_logs_arns
    }
  }

  # S3 Vectors maintains the index in the background:
  # docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-data-encryption.html
  statement {
    sid       = "S3VectorsIndexing"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["indexing.s3vectors.amazonaws.com"]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:s3vectors:${var.region}:${local.account}:bucket/${var.name}-vectors-*"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account]
    }
    condition {
      test     = "ForAnyValue:StringEquals"
      variable = "kms:EncryptionContextKeys"
      values   = ["aws:s3vectors:arn", "aws:s3vectors:resource-id"]
    }
  }

  # CloudFront reads the page through origin access control:
  # docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-restricting-access-to-s3.html
  dynamic "statement" {
    for_each = local.web ? [aws_cloudfront_distribution.web[0].arn] : []
    content {
      sid       = "CloudFrontReadsThePage"
      actions   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey*"]
      resources = ["*"]
      principals {
        type        = "Service"
        identifiers = ["cloudfront.amazonaws.com"]
      }
      condition {
        test     = "StringEquals"
        variable = "AWS:SourceArn"
        values   = [statement.value]
      }
    }
  }
}

resource "aws_kms_key" "data" {
  description             = "${var.name}: data at rest (logs, SSM, Lambda environment, S3, S3 Vectors)"
  enable_key_rotation     = true
  deletion_window_in_days = 7
  policy                  = data.aws_iam_policy_document.kms.json
}

resource "aws_kms_alias" "data" {
  name          = "alias/${var.name}-data"
  target_key_id = aws_kms_key.data.key_id
}

# Both S3 buckets: SSE-KMS with a bucket key, so S3 asks KMS for a data key per bucket, not per
# object (fewer KMS requests, lower cost).
resource "aws_s3_bucket_server_side_encryption_configuration" "chunks" {
  count  = local.kb_count
  bucket = aws_s3_bucket.chunks[0].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.data.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "web" {
  count  = local.web ? 1 : 0
  bucket = aws_s3_bucket.web[0].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.data.arn
    }
    bucket_key_enabled = true
  }
}
