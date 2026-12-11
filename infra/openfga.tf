# OpenFGA on a Lightsail container service, Nano (ADR-003). Real AWS only: on the floci
# workspace the Lambda talks to the local OpenFGA container instead (var.floci_openfga_url).
#
# The store lives in memory, so every deploy or restart starts empty and denies everything until
# `authz reconcile` refills it (design.md, Managing tuples). The endpoint is public, so a
# preshared key guards every API call; /healthz stays open for Lightsail's health check.
#
# The key is in Terraform state (Lightsail takes container environment variables in plain text,
# with no secrets store) and in SSM, where the Lambda and `authz reconcile` read it. State stays
# on this machine, git-ignored.
locals {
  openfga_count = local.floci ? 0 : 1
  openfga_api_url = (
    local.floci
    ? var.floci_openfga_url
    : trimsuffix(one(aws_lightsail_container_service.openfga[*].url), "/")
  )
}

resource "random_password" "openfga_key" {
  count   = local.openfga_count
  length  = 48
  special = false # it travels as a bearer token and an environment variable
}

resource "aws_ssm_parameter" "openfga_key" {
  count       = local.openfga_count
  name        = local.openfga_token_param
  description = "Preshared key for the OpenFGA server on Lightsail (ADR-003)"
  type        = "SecureString"
  key_id      = aws_kms_key.data.arn
  value       = random_password.openfga_key[0].result
}

resource "aws_lightsail_container_service" "openfga" {
  count = local.openfga_count
  name  = "${var.name}-openfga"
  power = "nano"
  scale = 1
}

resource "aws_lightsail_container_service_deployment_version" "openfga" {
  count        = local.openfga_count
  service_name = aws_lightsail_container_service.openfga[0].name

  container {
    container_name = "openfga"
    image          = "openfga/openfga:${var.openfga_version}"
    command        = ["run"]
    environment = {
      OPENFGA_DATASTORE_ENGINE     = "memory"
      OPENFGA_AUTHN_METHOD         = "preshared"
      OPENFGA_AUTHN_PRESHARED_KEYS = random_password.openfga_key[0].result
      OPENFGA_PLAYGROUND_ENABLED   = "false"
      OPENFGA_LOG_FORMAT           = "json"
    }
    ports = {
      "8080" = "HTTP"
    }
  }

  public_endpoint {
    container_name = "openfga"
    container_port = 8080
    health_check {
      path                = "/healthz"
      success_codes       = "200"
      interval_seconds    = 10
      timeout_seconds     = 5
      healthy_threshold   = 2
      unhealthy_threshold = 3
    }
  }
}
