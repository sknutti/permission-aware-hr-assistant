# infra

Terraform for the AWS side of the retrieval stack. One root module, two targets; the workspace
picks the target and keeps each target's state separate.

```sh
cd infra && terraform init
terraform workspace select floci   # Floci at http://localhost:4566 (create once: workspace new)
terraform workspace select aws     # real AWS, profile pa-rag, us-east-1
terraform plan && terraform apply
```

What it creates:

- both targets: an S3 vector bucket and a `chunks` index (float32, 1024 dims, cosine) for Titan v2
  embeddings. The chunk text and the KB's own bookkeeping are non-filterable metadata; the ACL
  fields stay filterable.
- `aws` only (Floci 2.5.0 has no `bedrock-agent`): a Bedrock Knowledge Base on that index, its
  service role, an S3 bucket of chunk files, and a data source with chunking `NONE` reading the
  `contextual/` prefix.

## Load the Knowledge Base

Each file is one chunk (the contextual chunk's `search_text`) with a `.metadata.json` sidecar
holding its `chunk_id`, `doc_id` and ACL fields:

```sh
uv run retrieval kb-export                       # -> build/kb/contextual/
aws --profile pa-rag s3 sync build/kb/contextual \
  "s3://$(terraform -chdir=infra output -raw chunks_bucket)/contextual/" --delete --exclude .kb-export
aws --profile pa-rag bedrock-agent start-ingestion-job \
  --knowledge-base-id "$(terraform -chdir=infra output -raw knowledge_base_id)" \
  --data-source-id "$(terraform -chdir=infra output -raw data_source_id)"
```

First ingest (2026-11-27): 1,580 files scanned, 1,580 indexed, 0 failed, about 6 minutes.

Then check the filters against the live KB (ids and metadata only, no chunk text):

```sh
AWS_PROFILE=pa-rag uv run retrieval kb-probe \
  --kb-id "$(terraform -chdir=infra output -raw knowledge_base_id)"   # -> results/kb-probe.md
```

## Floci caveat: plan and apply with `-refresh=false`

Floci 2.5.0 finds S3 Vectors resources by name but not by ARN (`GetVectorBucket` and `GetIndex`
with an ARN answer "The vector bucket null does not exist"). The provider reads by ARN, so a
normal plan on the `floci` workspace thinks both resources are gone and recreates them. Until
Floci fixes it:

```sh
terraform plan -refresh=false
terraform apply -refresh=false
```

The `aws` workspace needs no such flag.
