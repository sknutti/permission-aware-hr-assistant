#!/usr/bin/env bash
# Load the Knowledge Base on the aws workspace: export the contextual chunks, sync them to the
# chunks bucket, ingest, and wait. Safe to rerun: the sync uploads only changed files, and an
# ingestion job embeds only what changed. Prints ids and counts, never chunk text.
set -euo pipefail
cd "$(dirname "$0")/.."

export TF_WORKSPACE=aws AWS_PROFILE="${AWS_PROFILE:-pa-rag}"
tf_out() { terraform -chdir=infra output -raw "$1"; }
kb_id="$(tf_out knowledge_base_id)"
ds_id="$(tf_out data_source_id)"
bucket="$(tf_out chunks_bucket)"
prefix="$(tf_out chunks_prefix)"

uv run retrieval kb-export --out build/kb/contextual
aws s3 sync build/kb/contextual "s3://${bucket}/${prefix}" --delete --exclude .kb-export --only-show-errors

job="$(aws bedrock-agent start-ingestion-job --knowledge-base-id "$kb_id" --data-source-id "$ds_id" \
  --query ingestionJob.ingestionJobId --output text)"
echo "ingestion job ${job} started"
while true; do
  status="$(aws bedrock-agent get-ingestion-job --knowledge-base-id "$kb_id" --data-source-id "$ds_id" \
    --ingestion-job-id "$job" --query ingestionJob.status --output text)"
  case "$status" in
    COMPLETE) break ;;
    FAILED | STOPPED) echo "ingestion job ${job}: ${status}" >&2; exit 1 ;;
    *) sleep 15 ;;
  esac
done
aws bedrock-agent get-ingestion-job --knowledge-base-id "$kb_id" --data-source-id "$ds_id" \
  --ingestion-job-id "$job" --query ingestionJob.statistics --output json
