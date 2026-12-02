# ADR-003: OpenFGA on a Lightsail container service (Nano)

- **Status:** accepted
- **Date:** 2026-12-02
- **Related:** [`docs/design.md`](design.md) (Managing tuples), [ADR-002](adr-002-bedrock-kb-vs-pgvector.md)

## Decision

Run OpenFGA on AWS as a single-node Lightsail container service, Nano size: 0.25 vCPU and 512 MB
for $7 a month. It runs the public `openfga/openfga` image with preshared-key authentication and
no persistent storage. `authz reconcile` loads the tuples after every deployment or restart.
Local development and CI keep using OpenFGA in Docker, with the same model file.

Two options were close. Fargate costs more than our monthly budget once the Lambda can reach it.
Managed Auth0 FGA is free, but its trial allows 10 `ListObjects` calls a minute, and every
assistant query makes one.

## Context

OpenFGA is the only source of access decisions (`docs/design.md`). Locally it runs in Docker;
the deployed Lambda needs one it can call over the network. Our constraints:

- **Budget:** $25 a month and about $100 for the whole project, through Week 8.
- **No VPC so far:** the Lambda, Bedrock, the KB and S3 Vectors are all reached over public AWS
  endpoints with IAM.
- **The design's guarantees:** the after-check reads at `HIGHER_CONSISTENCY`, and access revoked
  mid-request is caught (`test_access_revoked_mid_query_is_caught`).
- **Scale:** 60 employees, 296 documents, 886 tuples.

## Options

Prices are for us-east-1, as of 2026-12-02.

| | **Lightsail container, Nano** (chosen) | **Fargate, private** | **Fargate behind an ALB** | **Auth0 FGA free trial** |
|---|---|---|---|---|
| Monthly cost | $7 flat | ~$25.50 | $30+ | $0 |
| What the cost is | Compute and an HTTPS endpoint | Task $7.21 (ARM, 0.25 vCPU, 0.5 GB); VPC interface endpoints for `bedrock-runtime` and `bedrock-agent-runtime`, $14.60; public IP to pull the image, $3.65 | ALB $16.43 before LCUs, task, public IPs | None published |
| How the Lambda reaches it | Built-in HTTPS endpoint, stable URL | Lambda joins the VPC | Through the ALB | Public HTTPS API |
| Storage | None kept; reload on start | Ephemeral; SQLite on EFS risks file-locking problems | Same | Managed |
| Rate limits | Ours (one small node) | Ours | Ours | `ListObjects` 10 a minute; Check and BatchCheck 20 a second; Write 20 a second |
| Consistency | Single node, no cache unless we turn one on | Same | Same | `HIGHER_CONSISTENCY` skips the cache "but it might still be affected by replication lag" |

Also ruled out:

- **App Runner** stopped accepting new customers on April 30, 2026.
- **EC2 t4g.nano** (~$7.40 a month with a public IP and disk) keeps state, but means patching a
  server and setting up TLS ourselves.
- **Cedar on Amazon Verified Permissions** would change the model and has no `ListObjects`
  (see `design.md`).

## Why Lightsail, and why not the others

- **Fargate's cost is networking, not compute.** The task is $7.21 a month. Reaching it privately
  puts the Lambda in a VPC, and then the Lambda needs interface endpoints to reach Bedrock. Public
  access needs an ALB. Either way it costs about the whole monthly budget.
- **Auth0 FGA's limit lands on the hot path.** Each assistant query makes one `ListObjects`, so 10
  a minute is 10 questions a minute across all users. Evals and the leak test would have to stay
  on local OpenFGA, which they do anyway. Its consistency is close to ours for a single-region
  app: the docs say replication lag "will be negligible" there, and `HIGHER_CONSISTENCY` skips
  the 10-second cache. The trial has no SLA and is "currently not time-limited", which Auth0
  reserves the right to change.
- **Lightsail is the cheapest option that we control.** One small node, a stable HTTPS URL, and
  no VPC, ALB or NAT.

## What we give up, and how we handle it

- **No persistent storage.** Lightsail documents no local-storage guarantee across a restart or
  redeploy, so we assume every restart starts with an empty store. The datastore engine is
  `memory`. *Amended 2026-12-02:* this first said `sqlite` on the container's disk. Tested
  locally, sqlite serves nothing until `openfga migrate` has run ("requires migrations: at
  revision '0', but requires '4'"), the official image has no shell to run migrate before
  `run`, and a Lightsail container service has no init step. On ephemeral disk sqlite was no
  more durable than `memory` anyway, and 886 tuples take a few MB of Nano's 512 MB.
  - **It fails closed.** An empty store has no tuples, so `ListObjects` returns nothing and every
    check is denied. Nobody sees a document they shouldn't; everyone sees nothing until the
    tuples are loaded.
  - **`authz reconcile` restores it** from the source of truth (`org.json` and the document ACLs),
    run after every deployment.
  - **The store id changes on every reload.** The app finds the store by name (`hr-assistant`)
    and reads its latest model when a Lambda container starts; nothing copies ids between
    deploys. A warm container still holding the old ids gets `authorization_model_not_found`:
    the app drops its cached client and answers 503 with `Retry-After: 1`, and the next request
    looks the store up again. Decided 2026-12-02, when reconcile was built (design.md, Managing
    tuples).
- **A public endpoint.** Anyone can reach the URL, so authentication is required:
  - `OPENFGA_AUTHN_METHOD=preshared` with a key in `OPENFGA_AUTHN_PRESHARED_KEYS`. The Lambda
    reads the key from SSM Parameter Store as a SecureString.
  - The playground stays off (`OPENFGA_PLAYGROUND_ENABLED=false`, the default).
  - TLS ends at Lightsail's endpoint; the key never crosses the internet in clear text.
- **The key is visible in places.** Lightsail takes plain environment variables and documents no
  secrets support. The key is therefore readable by anyone with Lightsail read access in this
  account, and it sits in Terraform state. Rotate it by deploying with two keys, switching the
  Lambda, then dropping the old one.
- **One node, no SLA beyond Lightsail's.** A restart means a short outage, then reconcile. That
  is acceptable for a demo.
- **Not on Floci.** Local development keeps OpenFGA in Docker. Only the Lightsail resources are
  tested against real AWS.

## Consequences

- OpenFGA hosting costs about $9 through the end of Week 8.
- The Terraform for it is `aws_lightsail_container_service` plus a deployment: image, port 8080,
  health check on `/healthz`, and the environment above.
- `authz reconcile` becomes part of every deploy, not just drift repair.
- The design's consistency claim stays true for the deployed system: one node, read directly.

## What would change this decision

- **Several instances or real users.** Then OpenFGA needs a shared datastore (Postgres), and
  Fargate or ECS with RDS becomes worth its cost, or an Auth0 FGA Enterprise contract.
- **A VPC for other reasons.** If the Lambda joins a VPC anyway, the endpoint cost is already
  paid, and Fargate becomes cheap to add.
- **Tuples written by the app at runtime** (Week 6 tools, for example). A restart would lose them
  until reconcile runs, so the source of truth would have to record them first.

## Sources

- [Auth0 FGA subscription plans](https://docs.fga.dev/subscription-plans): trial limits and rate limits; no published prices.
- [Auth0 FGA consistency modes](https://docs.fga.dev/writing-data/consistency-modes): cache, `HIGHER_CONSISTENCY`, replication lag.
- [OpenFGA README](https://github.com/openfga/openfga): "SQLite (beta)".
- [OpenFGA configuration](https://openfga.dev/docs/getting-started/setup-openfga/configure-openfga): preshared keys, playground, datastore engine.
- [Lightsail pricing](https://aws.amazon.com/lightsail/pricing/) and [container services FAQ](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-faq-containers.html): Nano size and price, HTTPS endpoint, public registries only.
- [Fargate pricing](https://aws.amazon.com/fargate/pricing/), [PrivateLink pricing](https://aws.amazon.com/privatelink/pricing/), [VPC pricing](https://aws.amazon.com/vpc/pricing/), [Elastic Load Balancing pricing](https://aws.amazon.com/elasticloadbalancing/pricing/).
- [App Runner](https://aws.amazon.com/apprunner/): closed to new customers from April 30, 2026.
