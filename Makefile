# Deploy, test and tear down the stack. Two targets from one Terraform root (infra/README.md):
# `-local` runs against Floci at localhost:4566 and the local OpenFGA at localhost:8080; the
# plain names run against real AWS with the pa-rag profile. TF_WORKSPACE pins every Terraform
# command to its target, whichever workspace is selected.
#
#   make deploy-local smoke-local     # Floci first
#   make plan                         # what `make deploy` would change on AWS
#   make deploy smoke                 # AWS: Lightsail bills from here on ($7 a month)
#   make web-dev                      # the page on localhost:5173, against the AWS API
#   make destroy                      # AWS: everything, the Knowledge Base included
#
# `make deploy` asks before it applies; APPLY_FLAGS=-auto-approve skips the question.

SHELL := bash
.SHELLFLAGS := -euo pipefail -c
.PHONY: package web deploy-local smoke-local destroy-local plan deploy smoke web-dev destroy

TF := terraform -chdir=infra
FLOCI_URL := http://localhost:4566
FLOCI := TF_WORKSPACE=floci AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=us-east-1
AWS := TF_WORKSPACE=aws AWS_PROFILE=pa-rag AWS_DEFAULT_REGION=us-east-1
APPLY_FLAGS ?=

# Each target keeps its own seeded passwords (git-ignored, mode 600).
FLOCI_USERS := --users-file .cognito-users-floci
AWS_USERS := --users-file .cognito-users-aws

package:
	scripts/package_lambda.sh

# The page (web/): test, typecheck and build into web/dist.
web:
	cd web && npm ci --silent && npm test --silent && npm run build --silent

# --- Floci -------------------------------------------------------------------------------
# -refresh=false: Floci 2.5.0 can't read S3 Vectors resources by ARN (infra/README.md).

deploy-local: package
	$(FLOCI) $(TF) apply -refresh=false $(APPLY_FLAGS)
	uv run authz reconcile --api-url http://localhost:8080
	$(FLOCI) uv run python -m api.users seed $(FLOCI_USERS) --endpoint-url $(FLOCI_URL) \
	  --pool "$$($(FLOCI) $(TF) output -raw user_pool_id)"

# Floci's JWT authorizer refuses every token, so this invokes the Lambda directly. An allowed
# caller passes authorization and then fails at the missing Knowledge Base: 500, not 200.
smoke-local:
	$(FLOCI) uv run python -m api.users smoke $(FLOCI_USERS) --endpoint-url $(FLOCI_URL) \
	  --pool "$$($(FLOCI) $(TF) output -raw user_pool_id)" \
	  --client "$$($(FLOCI) $(TF) output -raw user_pool_client_id)" \
	  --invoke "$$($(FLOCI) $(TF) output -raw function_name)" --allowed-status 500

destroy-local:
	$(FLOCI) $(TF) destroy -refresh=false $(APPLY_FLAGS)

# --- AWS ---------------------------------------------------------------------------------

plan: package
	$(AWS) $(TF) plan

# The store is in memory: every deploy can restart OpenFGA empty, so reconcile always runs.
deploy: package web
	$(AWS) $(TF) apply $(APPLY_FLAGS)
	scripts/kb_load.sh
	OPENFGA_API_TOKEN="$$($(AWS) aws ssm get-parameter --with-decryption \
	  --name "$$($(AWS) $(TF) output -raw openfga_token_param)" \
	  --query Parameter.Value --output text)" \
	  uv run authz reconcile --api-url "$$($(AWS) $(TF) output -raw openfga_api_url)"
	$(AWS) uv run python -m api.users seed $(AWS_USERS) \
	  --pool "$$($(AWS) $(TF) output -raw user_pool_id)"
	$(AWS) aws s3 sync web/dist "s3://$$($(AWS) $(TF) output -raw web_bucket)" \
	  --delete --exclude config.json --only-show-errors
	$(AWS) aws cloudfront create-invalidation --paths '/*' --query Invalidation.Id --output text \
	  --distribution-id "$$($(AWS) $(TF) output -raw web_distribution_id)"
	@echo "page: $$($(AWS) $(TF) output -raw web_url)"

smoke:
	$(AWS) uv run python -m api.users smoke $(AWS_USERS) \
	  --pool "$$($(AWS) $(TF) output -raw user_pool_id)" \
	  --client "$$($(AWS) $(TF) output -raw user_pool_client_id)" \
	  --api "$$($(AWS) $(TF) output -raw api_url)"

# The page from Vite's dev server, signing in through the deployed Cognito and calling the
# deployed API through Vite's proxy (web/vite.config.ts), as CloudFront does.
web-dev:
	$(AWS) $(TF) output -json web_config > web/public/config.json
	cd web && API_URL="$$($(AWS) $(TF) output -raw api_url)" npm run dev

destroy:
	$(AWS) $(TF) destroy $(APPLY_FLAGS)
