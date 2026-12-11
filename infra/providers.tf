# One provider config, two targets. The workspace picks the target and keeps the state apart:
#   terraform workspace select floci   # local emulator at http://localhost:4566, fake credentials
#   terraform workspace select aws     # real AWS, the pa-rag profile
locals {
  target = terraform.workspace
  floci  = local.target == "floci"
  # Only the services this config touches are pointed at Floci; null keeps the AWS default.
  floci_endpoint = local.floci ? var.floci_endpoint : null
}

provider "aws" {
  region  = var.region
  profile = local.floci ? null : var.aws_profile

  # Floci accepts any credentials and has no account or metadata service to ask.
  access_key                  = local.floci ? "test" : null
  secret_key                  = local.floci ? "test" : null
  skip_credentials_validation = local.floci
  skip_requesting_account_id  = local.floci
  skip_metadata_api_check     = local.floci

  endpoints {
    s3vectors    = local.floci_endpoint
    s3           = local.floci_endpoint
    iam          = local.floci_endpoint
    sts          = local.floci_endpoint
    lambda       = local.floci_endpoint
    apigatewayv2 = local.floci_endpoint
    cognitoidp   = local.floci_endpoint
    logs         = local.floci_endpoint
    ssm          = local.floci_endpoint
    lightsail    = local.floci_endpoint
    kms          = local.floci_endpoint
  }

  default_tags {
    tags = {
      project = "permission-aware-hr-assistant"
      target  = local.target
    }
  }
}
