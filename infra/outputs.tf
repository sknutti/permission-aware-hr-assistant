output "vector_bucket_name" {
  value = aws_s3vectors_vector_bucket.kb.vector_bucket_name
}

output "index_arn" {
  value = aws_s3vectors_index.chunks.index_arn
}

output "chunks_bucket" {
  value = one(aws_s3_bucket.chunks[*].bucket)
}

output "chunks_prefix" {
  value = local.chunk_prefix
}

output "knowledge_base_id" {
  value = one(aws_bedrockagent_knowledge_base.hr[*].id)
}

output "data_source_id" {
  value = one(aws_bedrockagent_data_source.chunks[*].data_source_id)
}

output "api_url" {
  value = aws_apigatewayv2_stage.default.invoke_url
}

output "user_pool_id" {
  value = aws_cognito_user_pool.users.id
}

output "user_pool_client_id" {
  value = aws_cognito_user_pool_client.web.id
}

output "openfga_api_url" {
  value = local.openfga_api_url
}

output "openfga_token_param" {
  value = local.floci ? null : local.openfga_token_param
}

output "function_name" {
  value = aws_lambda_function.api.function_name
}

output "web_url" {
  value = local.web_url
}

output "web_bucket" {
  value = one(aws_s3_bucket.web[*].bucket)
}

output "web_distribution_id" {
  value = one(aws_cloudfront_distribution.web[*].id)
}

output "web_config" {
  value = local.web_config
}

# evals/pii_scan.py: the PII guardrail and its pinned version.
output "pii_guardrail_id" {
  value = one(aws_bedrock_guardrail.pii[*].guardrail_id)
}

output "pii_guardrail_version" {
  value = one(aws_bedrock_guardrail_version.pii[*].version)
}
