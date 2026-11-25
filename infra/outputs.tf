output "vector_bucket_name" {
  value = aws_s3vectors_vector_bucket.kb.vector_bucket_name
}

output "index_arn" {
  value = aws_s3vectors_index.chunks.index_arn
}
