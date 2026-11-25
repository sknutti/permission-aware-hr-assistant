# infra

Terraform for the AWS side of the retrieval stack. One root module, two targets; the workspace
picks the target and keeps each target's state separate.

```sh
cd infra && terraform init
terraform workspace select floci   # Floci at http://localhost:4566 (create once: workspace new)
terraform workspace select aws     # real AWS, profile pa-rag, us-east-1
terraform plan && terraform apply
```

What it creates so far: an S3 vector bucket and a `chunks` index (float32, 1024 dims, cosine) for
Titan v2 embeddings. The chunk text and the KB's own bookkeeping are non-filterable metadata; the
ACL fields stay filterable.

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
