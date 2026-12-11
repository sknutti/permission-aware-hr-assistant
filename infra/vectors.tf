# S3 Vectors: the store behind the Bedrock Knowledge Base (Titan v2, 1024 dims, cosine).
check "known_workspace" {
  assert {
    condition     = contains(["floci", "aws"], terraform.workspace)
    error_message = "Select the floci or aws workspace (terraform workspace select floci)."
  }
}

resource "aws_s3vectors_vector_bucket" "kb" {
  vector_bucket_name = "${var.name}-vectors-${local.target}"
  force_destroy      = true # lab data, rebuilt from corpus/ at any time

  # Fixed at creation: a change replaces the bucket, its index and the Knowledge Base. AWS only:
  # Floci 2.5.0 can't delete a vector bucket by ARN, so a replacement fails there.
  encryption_configuration = local.floci ? null : [{
    sse_type    = "aws:kms"
    kms_key_arn = aws_kms_key.data.arn
  }]
}

resource "aws_s3vectors_index" "chunks" {
  vector_bucket_name = aws_s3vectors_vector_bucket.kb.vector_bucket_name
  index_name         = "chunks"
  data_type          = "float32"
  dimension          = 1024
  distance_metric    = "cosine"

  # The KB stores each chunk's text and its own bookkeeping as metadata. Filterable metadata
  # has a tight size limit, so keep those non-filterable; the ACL fields stay filterable.
  metadata_configuration {
    non_filterable_metadata_keys = ["AMAZON_BEDROCK_TEXT", "AMAZON_BEDROCK_METADATA"]
  }

  # A new bucket has the same name, so nothing else changes in the plan, but `force_destroy`
  # deleted this index with the old bucket. Replace it too.
  lifecycle {
    replace_triggered_by = [aws_s3vectors_vector_bucket.kb]
  }
}
