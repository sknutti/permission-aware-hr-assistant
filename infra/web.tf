# The page (web/): a private S3 bucket behind CloudFront, and Cognito managed login for sign-in
# (authorization code + PKCE; the page never sees a password). `aws` only: Floci 2.5.0 has no
# CloudFront, and its JWT authorizer refuses every token anyway (infra/README.md).
#
# The API is served from the same distribution (/summaries/*, /documents/*, /employees, never
# cached), so the page and the API share one origin: no CORS, and the page may connect only to
# itself and Cognito. `make deploy` builds web/ and syncs it here; config.json (below) says
# where the sign-in pages are, so one build serves any deploy.

locals {
  web            = !local.floci
  web_url        = local.web ? "https://${aws_cloudfront_distribution.web[0].domain_name}" : null
  web_origins    = compact([local.web_url, var.web_dev_origin]) # sign-in callbacks
  cognito_domain = local.web ? "${aws_cognito_user_pool_domain.web[0].domain}.auth.${var.region}.amazoncognito.com" : ""
  cognito_issuer = "https://cognito-idp.${var.region}.amazonaws.com/${aws_cognito_user_pool.users.id}"
  api_host       = replace(aws_apigatewayv2_api.http.api_endpoint, "https://", "")

  # Where the page finds the sign-in pages (web/src/auth.ts). Not secret: all of it is public.
  web_config = local.web ? {
    authority     = local.cognito_issuer
    clientId      = aws_cognito_user_pool_client.web.id
    cognitoDomain = "https://${local.cognito_domain}"
  } : null
}

# --- Sign-in: a Cognito prefix domain with managed login (v2) and its default branding.

resource "random_string" "domain" {
  count   = local.web ? 1 : 0
  length  = 6
  special = false
  upper   = false
}

resource "aws_cognito_user_pool_domain" "web" {
  count                 = local.web ? 1 : 0
  domain                = "${var.name}-${random_string.domain[0].result}"
  user_pool_id          = aws_cognito_user_pool.users.id
  managed_login_version = 2
}

# Managed login v2 shows nothing for a client without a branding style.
resource "aws_cognito_managed_login_branding" "web" {
  count                       = local.web ? 1 : 0
  user_pool_id                = aws_cognito_user_pool.users.id
  client_id                   = aws_cognito_user_pool_client.web.id
  use_cognito_provided_values = true
}

# --- The page: private bucket, read only by this distribution (origin access control).

resource "aws_s3_bucket" "web" {
  count         = local.web ? 1 : 0
  bucket_prefix = "${var.name}-web-"
  force_destroy = true # built files only; `make deploy` rebuilds them
}

resource "aws_s3_bucket_public_access_block" "web" {
  count                   = local.web ? 1 : 0
  bucket                  = aws_s3_bucket.web[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "web" {
  count  = local.web ? 1 : 0
  bucket = aws_s3_bucket.web[0].id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_cloudfront_origin_access_control" "web" {
  count                             = local.web ? 1 : 0
  name                              = "${var.name}-web"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

data "aws_iam_policy_document" "web_bucket" {
  count = local.web ? 1 : 0
  statement {
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.web[0].arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.web[0].arn]
    }
  }
}

resource "aws_s3_bucket_policy" "web" {
  count      = local.web ? 1 : 0
  bucket     = aws_s3_bucket.web[0].id
  policy     = data.aws_iam_policy_document.web_bucket[0].json
  depends_on = [aws_s3_bucket_public_access_block.web]
}

# Tokens live in the page, so the page may run only its own scripts and talk only to its own
# origin (the API included) and Cognito. No framing, no sniffing, HTTPS only.
resource "aws_cloudfront_response_headers_policy" "web" {
  count = local.web ? 1 : 0
  name  = "${var.name}-web"

  security_headers_config {
    content_security_policy {
      override = true
      content_security_policy = join("; ", [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "connect-src 'self' https://${local.cognito_domain} https://cognito-idp.${var.region}.amazonaws.com",
        "frame-ancestors 'none'",
        "base-uri 'none'",
        "form-action 'none'",
        "object-src 'none'",
      ])
    }
    frame_options {
      override     = true
      frame_option = "DENY"
    }
    content_type_options {
      override = true
    }
    referrer_policy {
      override        = true
      referrer_policy = "no-referrer"
    }
    strict_transport_security {
      override                   = true
      access_control_max_age_sec = 31536000
      include_subdomains         = true
    }
  }
}

resource "aws_cloudfront_distribution" "web" {
  count               = local.web ? 1 : 0
  enabled             = true
  comment             = "${var.name} web"
  default_root_object = "index.html"
  price_class         = "PriceClass_100"

  origin {
    origin_id                = "web"
    domain_name              = aws_s3_bucket.web[0].bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.web[0].id
  }

  origin {
    origin_id   = "api"
    domain_name = local.api_host
    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
      origin_read_timeout    = 30 # the API's own integration timeout
    }
  }

  # The API: never cached; every viewer header but Host reaches it (Authorization included),
  # so the JWT authorizer sees the request as if the page had called it directly.
  dynamic "ordered_cache_behavior" {
    for_each = ["/summaries/*", "/documents/*", "/employees"]
    content {
      path_pattern               = ordered_cache_behavior.value
      target_origin_id           = "api"
      viewer_protocol_policy     = "https-only"
      allowed_methods            = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
      cached_methods             = ["GET", "HEAD"]
      cache_policy_id            = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" # Managed-CachingDisabled
      origin_request_policy_id   = "b689b0a8-53d0-40ab-baf2-68738e2966ac" # Managed-AllViewerExceptHostHeader
      response_headers_policy_id = aws_cloudfront_response_headers_policy.web[0].id
    }
  }

  default_cache_behavior {
    target_origin_id           = "web"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = "658327ea-f89d-4fab-a63d-7e88639e58f6" # Managed-CachingOptimized
    response_headers_policy_id = aws_cloudfront_response_headers_policy.web[0].id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }
}

# `make deploy` syncs the build with --exclude config.json, so the sync never deletes it.
resource "aws_s3_object" "web_config" {
  count         = local.web ? 1 : 0
  bucket        = aws_s3_bucket.web[0].id
  key           = "config.json"
  content_type  = "application/json"
  cache_control = "no-cache"
  content       = jsonencode(local.web_config)
}
