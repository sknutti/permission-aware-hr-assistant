# infra

Terraform for the AWS side: the retrieval stack and the API. One root module, two targets; the
workspace picks the target and keeps each target's state separate.

```sh
scripts/package_lambda.sh          # first: the Lambda zip (24 MB; 54 MB unzipped, corpus included)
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
  limited to its log group, the KB, Haiku 4.5 and one SSM parameter; an HTTP API whose three routes,
  `POST /summaries/{employee_id}`, `GET /documents/{doc_id}` (the source behind a citation) and
  `GET /employees` (whom the caller may summarize), sit behind Cognito's JWT authorizer, with throttling and access logs of ids and status codes.
- `aws` only (Floci 2.5.0 has no CloudFront): the page (`web/`, React) in a private S3 bucket
  behind CloudFront, and Cognito managed login (v2) for sign-in, authorization code + PKCE. The
  API is served from the same distribution (`/summaries/*`, `/documents/*`, `/employees`, never
  cached), so the page calls its own origin: no CORS, and its Content-Security-Policy lets it
  connect only to itself and Cognito. `http://localhost:5173` is also an allowed callback, for
  `make web-dev`; set `web_dev_origin = ""` to drop it.
- `aws` only: OpenFGA on a Lightsail container service, Nano, `memory` datastore, preshared key
  in SSM (ADR-003). On `floci` the Lambda uses the local OpenFGA container instead.
- both targets: one customer managed KMS key, `alias/pa-hr-data`, with yearly rotation
  ([kms.tf](kms.tf)). It encrypts both log groups and the Lambda's environment; on `aws` also the
  OpenFGA key in SSM, both S3 buckets (with a bucket key) and the vector bucket. Its policy lets
  each service use it only for its own resources here. Cognito, Lightsail and the guardrail keep
  AWS-owned keys. About $1 a month.

After a deploy, `scripts/iam_check.py` checks both runtime roles on AWS with the IAM policy
simulator (read-only, free): each action they must do is allowed, and each near miss (another
model, another parameter, the key through another service) is denied. 34 of 34 on 2026-12-11.

Bedrock model invocation logging is an account setting, and it is off (checked 2026-12-02:
`aws bedrock get-model-invocation-logging-configuration` returns no configuration). Nothing
stores prompts or completions; keep it that way (docs/design.md, logging).

## Deploy, smoke test, destroy

The `Makefile` at the repo root runs the whole sequence for either target:

```sh
make deploy-local smoke-local   # Floci: package, apply, reconcile, seed; then the smoke test
make plan                       # AWS: what would change
make deploy smoke               # AWS: package, build the page, apply, load the KB, reconcile,
                                # seed, upload the page; smoke test
make web-dev                    # the page on localhost:5173 against the deployed API and Cognito
make destroy                    # AWS: everything, the Knowledge Base included
```

`seed` creates nine Cognito users with fresh passwords in `.cognito-users-<target>` (git-ignored,
mode 600): four around e005 for the smoke test (subject, manager, HR partner, peer), and the
cast of [docs/walkthrough.md](../docs/walkthrough.md) around e038. `smoke` signs in the first four
and expects 200, 200, 200, 403, then 401 for an ID token and 401 for no token. On Floci the smoke
test invokes the Lambda directly (see the caveat below), and an allowed caller gets 500, because
the request passes authorization and then fails at the missing Knowledge Base.

`make deploy` prints the page's URL. Sign in there as any seeded user (passwords in
`.cognito-users-aws`): the manager e003 gets a summary of e005 whose citations open their sources;
the peer e014 is refused. The first deploy of CloudFront takes several minutes.

`make destroy` takes about 3.5 minutes, nearly all of it CloudFront disabling and then deleting
the distribution (checked 2026-12-03: 38 resources in 213 s). It leaves nothing behind: no
state, and no Lightsail service, user pool, KB, vector bucket, Lambda, API, parameter, bucket,
role, log group, CloudFront distribution or headers policy named `pa-hr`. Lightsail finishes
deleting the container service in the background, though, and refuses a new one with the same
name until it has: wait a few minutes before deploying again. The KMS key is the one exception:
KMS waits at least 7 days before it deletes a key, so `make destroy` leaves it disabled and
scheduled for deletion, and the next deploy creates a new one. A redeploy re-ingests all 1,580 chunks (about 6 minutes, a few cents).

OpenFGA on Lightsail keeps its store in memory, so after every deploy or restart the store is
empty and every request is denied until reconcile refills it. `make deploy` always reconciles;
after a restart alone, run the reconcile line from the `deploy` target.

## Floci caveat: its JWT authorizer refuses every token

Floci 2.5.0 answers `{"message":"Unauthorized"}` to every Cognito token it issued itself, access
or ID, with or without `Bearer`, although the authorizer's issuer and audience match the token
and the pool's JWKS is served (checked 2026-12-02). The Lambda behind it is tested on Floci by
invoking it directly with an HTTP API event (see `packages/api/tests/test_lambda_handler.py` for
the shape): no claims and an ID token get 401, the peer 403 (so the Lambda reached the local
OpenFGA), the manager 500 (no Knowledge Base on Floci). `make smoke-local` does the same with real
Cognito tokens. The authorizer itself is tested on AWS.

## Load the Knowledge Base

`make deploy` runs `scripts/kb_load.sh`, which does the following and waits for the ingestion
job. Each file is one chunk (the contextual chunk's `search_text`) with a `.metadata.json` sidecar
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

## CI access (`infra/ci`)

A separate root, so `make destroy` leaves it in place: GitHub's OIDC provider and the role
`pa-hr-evals-ci`, which the on-demand eval workflow (`.github/workflows/evals-live.yml`)
assumes. It trusts only a job in the repo's `evals` environment (main branch only, a required reviewer
approves each run), and it may invoke only Sonnet 4.6
and Haiku 4.5 (through their US inference profiles) and Titan v2. No stored AWS keys.

```sh
cd infra/ci && terraform init && terraform apply   # profile pa-rag; IAM only, no cost
terraform output -raw role_arn                     # the `evals` environment's AWS_ROLE_ARN
```

