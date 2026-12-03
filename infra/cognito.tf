# Who may call the API. A user pool with no self sign-up: users are seeded by an admin, each with
# their employee id as username (e003). The API reads the caller from the access token's
# `username` claim (packages/api/src/api/identity.py); Cognito never lets a username change, so
# there is no attribute for a user to rewrite.
resource "aws_cognito_user_pool" "users" {
  name = "${var.name}-users"

  admin_create_user_config {
    allow_admin_create_user_only = true
  }

  username_configuration {
    case_sensitive = false
  }

  password_policy {
    minimum_length                   = 14
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = true
    temporary_password_validity_days = 3
  }

  # Synthetic lab users: nothing to recover by email, and no MFA device to enroll.
  account_recovery_setting {
    recovery_mechanism {
      name     = "admin_only"
      priority = 1
    }
  }
}

# The browser page's client: public, so no secret. The page signs in through managed login with
# the authorization code grant and PKCE (infra/web.tf), scope `openid`: the access token it gets
# carries `username`, which is all the API reads. ADMIN_USER_PASSWORD_AUTH lets the smoke test
# sign seeded users in from the CLI with IAM credentials.
resource "aws_cognito_user_pool_client" "web" {
  name         = "${var.name}-web"
  user_pool_id = aws_cognito_user_pool.users.id

  generate_secret = false
  explicit_auth_flows = [
    "ALLOW_USER_SRP_AUTH",
    "ALLOW_REFRESH_TOKEN_AUTH",
    "ALLOW_ADMIN_USER_PASSWORD_AUTH",
  ]
  # aws only: Floci has no managed login. Callbacks: the CloudFront page and the dev server.
  allowed_oauth_flows_user_pool_client = local.web
  allowed_oauth_flows                  = local.web ? ["code"] : null
  allowed_oauth_scopes                 = local.web ? ["openid"] : null
  supported_identity_providers         = local.web ? ["COGNITO"] : null
  callback_urls                        = local.web ? [for o in local.web_origins : "${o}/"] : null
  logout_urls                          = local.web ? [for o in local.web_origins : "${o}/"] : null

  prevent_user_existence_errors = "ENABLED"
  enable_token_revocation       = true

  access_token_validity  = 60
  id_token_validity      = 60
  refresh_token_validity = 1
  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "days"
  }
}
