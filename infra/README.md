# infra

Terraform for the AWS side: the retrieval stack and the API. One root module, two targets; the
workspace picks the target and keeps each target's state separate.

```sh
scripts/package_lambda.sh          # first: the Lambda zip (23 MB; 53 MB unzipped)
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
- both targets: the API. A Cognito user pool (admin-created users only, username = employee id)
  and a public app client; the Lambda (`python3.14`, arm64, FastAPI behind Mangum) with a role
  limited to its log group, the KB, Haiku 4.5 and one SSM parameter; an HTTP API whose one route,
  `POST /summaries/{employee_id}`, sits behind Cognito's JWT authorizer, with throttling and
  access logs of ids and status codes.
- `aws` only: OpenFGA on a Lightsail container service, Nano, `memory` datastore, preshared key
  in SSM (ADR-003). On `floci` the Lambda uses the local OpenFGA container instead.

Bedrock model invocation logging is an account setting, and it is off (checked 2026-12-02:
`aws bedrock get-model-invocation-logging-configuration` returns no configuration). Nothing
stores prompts or completions; keep it that way (docs/design.md, logging).

## Users and a smoke test

```sh
POOL=$(terraform -chdir=infra output -raw user_pool_id)
CLIENT=$(terraform -chdir=infra output -raw user_pool_client_id)
uv run python -m api.users seed  --pool "$POOL"     # 4 users around e005; passwords in .cognito-users
uv run python -m api.users smoke --pool "$POOL" --client "$CLIENT" \
  --api "$(terraform -chdir=infra output -raw api_url)"   # expects 200, 200, 200, 403, 401, 401
```

On `floci` add `--endpoint-url http://localhost:4566` and fake credentials
(`AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=us-east-1`), and use
`http://<api id>.execute-api.localhost.localstack.cloud:4566` as the API.

After every deploy or OpenFGA restart the store is empty and every request is denied until:

```sh
OPENFGA_API_TOKEN=$(aws --profile pa-rag ssm get-parameter --with-decryption \
  --name "$(terraform -chdir=infra output -raw openfga_token_param)" \
  --query Parameter.Value --output text) \
uv run authz reconcile --api-url "$(terraform -chdir=infra output -raw openfga_api_url)"
```

## Floci caveat: its JWT authorizer refuses every token

Floci 2.5.0 answers `{"message":"Unauthorized"}` to every Cognito token it issued itself, access
or ID, with or without `Bearer`, although the authorizer's issuer and audience match the token
and the pool's JWKS is served (checked 2026-12-02). The Lambda behind it is tested on Floci by
invoking it directly with an HTTP API event (see `packages/api/tests/test_lambda_handler.py` for
the shape): no claims and an ID token get 401, the peer 403 (so the Lambda reached the local
OpenFGA), the manager 500 (no Knowledge Base on Floci). The authorizer itself is tested on AWS.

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
