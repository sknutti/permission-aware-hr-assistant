# The Bedrock Knowledge Base on the S3 Vectors index, fed from an S3 bucket of pre-chunked files
# (`uv run retrieval kb-export`, then `aws s3 sync`). Real AWS only: Floci 2.5.0 has no
# bedrock-agent service, so on the floci workspace every resource here has count 0.
locals {
  kb_count     = local.floci ? 0 : 1
  account_id   = one(data.aws_caller_identity.current[*].account_id)
  titan_v2_arn = "arn:aws:bedrock:${var.region}::foundation-model/amazon.titan-embed-text-v2:0"
  chunk_prefix = "contextual/" # the twin's winning chunking
}

data "aws_caller_identity" "current" {
  count = local.kb_count
}

resource "aws_s3_bucket" "chunks" {
  count         = local.kb_count
  bucket        = "${var.name}-kb-chunks-${local.account_id}"
  force_destroy = true # lab data, re-exported from corpus/ at any time
}

resource "aws_s3_bucket_public_access_block" "chunks" {
  count                   = local.kb_count
  bucket                  = aws_s3_bucket.chunks[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# The KB's service role. The trust policy can't name this KB's ARN (the KB needs the role first),
# so it allows any KB in this account and region.
data "aws_iam_policy_document" "kb_trust" {
  count = local.kb_count
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["bedrock.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:bedrock:${var.region}:${local.account_id}:knowledge-base/*"]
    }
  }
}

data "aws_iam_policy_document" "kb" {
  count = local.kb_count
  statement {
    sid       = "EmbedWithTitanV2"
    actions   = ["bedrock:InvokeModel"]
    resources = [local.titan_v2_arn]
  }
  statement {
    sid       = "ListChunkFiles"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.chunks[0].arn]
    condition {
      test     = "StringEquals"
      variable = "aws:ResourceAccount"
      values   = [local.account_id]
    }
  }
  statement {
    sid       = "ReadChunkFiles"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.chunks[0].arn}/*"]
    condition {
      test     = "StringEquals"
      variable = "aws:ResourceAccount"
      values   = [local.account_id]
    }
  }
  statement {
    sid = "WriteTheVectorIndex"
    actions = [
      "s3vectors:PutVectors",
      "s3vectors:GetVectors",
      "s3vectors:DeleteVectors",
      "s3vectors:QueryVectors",
      "s3vectors:GetIndex",
    ]
    resources = [aws_s3vectors_index.chunks.index_arn]
  }
  # Both stores are encrypted with the data key (kms.tf). Bedrock docs, encryption-kb.html:
  # Decrypt through S3 for the chunk files; S3 Vectors docs: Decrypt for every vector
  # operation, GenerateDataKey for writes.
  statement {
    sid       = "DecryptChunkFiles"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.data.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3.${var.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "UseTheVectorIndexKey"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.data.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3vectors.${var.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "kb" {
  count              = local.kb_count
  name               = "${var.name}-kb"
  assume_role_policy = data.aws_iam_policy_document.kb_trust[0].json
}

resource "aws_iam_role_policy" "kb" {
  count  = local.kb_count
  name   = "kb-access"
  role   = aws_iam_role.kb[0].id
  policy = data.aws_iam_policy_document.kb[0].json
}

resource "aws_bedrockagent_knowledge_base" "hr" {
  count    = local.kb_count
  name     = "${var.name}-kb"
  role_arn = aws_iam_role.kb[0].arn

  knowledge_base_configuration {
    type = "VECTOR"
    vector_knowledge_base_configuration {
      embedding_model_arn = local.titan_v2_arn
      embedding_model_configuration {
        bedrock_embedding_model_configuration {
          dimensions          = aws_s3vectors_index.chunks.dimension
          embedding_data_type = "FLOAT32"
        }
      }
    }
  }

  storage_configuration {
    type = "S3_VECTORS"
    s3_vectors_configuration {
      index_arn = aws_s3vectors_index.chunks.index_arn
    }
  }

  depends_on = [aws_iam_role_policy.kb] # the role must carry its permissions before the KB uses it

  # A new index keeps its ARN, but its vectors are gone: start from a new KB, which `make deploy`
  # then loads.
  lifecycle {
    replace_triggered_by = [aws_s3vectors_index.chunks]
  }
}

resource "aws_bedrockagent_data_source" "chunks" {
  count             = local.kb_count
  knowledge_base_id = aws_bedrockagent_knowledge_base.hr[0].id
  name              = "contextual-chunks"
  # RETAIN: deleting the data source leaves its vectors, which go with the index on destroy.
  # DELETE removed all 1,580 one at a time first and outlasted the provider's wait (2026-12-02).
  data_deletion_policy = "RETAIN"

  data_source_configuration {
    type = "S3"
    s3_configuration {
      bucket_arn         = aws_s3_bucket.chunks[0].arn
      inclusion_prefixes = [local.chunk_prefix]
    }
  }

  # The files are already chunks: one file, one vector. Can't be changed after creation.
  vector_ingestion_configuration {
    chunking_configuration {
      chunking_strategy = "NONE"
    }
  }
}
