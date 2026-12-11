# The front door: an API Gateway HTTP API with Cognito's JWT authorizer on the one route. The
# authorizer checks signature, issuer, audience (the app client) and expiry before the Lambda
# runs; the app then requires an access token and reads `username` (api/identity.py). A request
# with no valid token never reaches the Lambda.
resource "aws_apigatewayv2_api" "http" {
  name          = "${var.name}-api"
  protocol_type = "HTTP"

  # No CORS: the page reaches the API through its own CloudFront distribution (infra/web.tf),
  # one origin, so the browser never makes a cross-origin call.
}

resource "aws_apigatewayv2_authorizer" "cognito" {
  api_id           = aws_apigatewayv2_api.http.id
  name             = "cognito"
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  jwt_configuration {
    # Floci's Cognito signs tokens with its own address as the issuer.
    issuer = (
      local.floci
      ? "${var.floci_endpoint}/${aws_cognito_user_pool.users.id}"
      : "https://cognito-idp.${var.region}.amazonaws.com/${aws_cognito_user_pool.users.id}"
    )
    audience = [aws_cognito_user_pool_client.web.id]
  }
}

resource "aws_apigatewayv2_integration" "lambda" {
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 30000
}

resource "aws_apigatewayv2_route" "summaries" {
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "POST /summaries/{employee_id}"
  target             = "integrations/${aws_apigatewayv2_integration.lambda.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito.id
}

resource "aws_apigatewayv2_route" "documents" {
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "GET /documents/{doc_id}"
  target             = "integrations/${aws_apigatewayv2_integration.lambda.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito.id
}

resource "aws_apigatewayv2_route" "employees" {
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "GET /employees"
  target             = "integrations/${aws_apigatewayv2_integration.lambda.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito.id
}

resource "aws_cloudwatch_log_group" "api_access" {
  name              = "/aws/apigateway/${var.name}-api"
  retention_in_days = 7
  kms_key_id        = aws_kms_key.data.arn
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true

  # Low limits: a lab API with a $25 monthly budget, where each request costs Haiku calls.
  default_route_settings {
    throttling_burst_limit = 10
    throttling_rate_limit  = 5
  }

  # Ids and outcomes only; no headers, so no tokens. requestId joins the app's own log line.
  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.api_access.arn
    format = jsonencode({
      requestId      = "$context.requestId"
      routeKey       = "$context.routeKey"
      status         = "$context.status"
      authorizer     = "$context.authorizer.error"
      caller         = "$context.authorizer.claims.username"
      latencyMs      = "$context.responseLatency"
      integrationErr = "$context.integrationErrorMessage"
    })
  }
}

# Only this API may invoke the function, and only through its three routes.
resource "aws_lambda_permission" "api" {
  statement_id  = "AllowHttpApi"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/POST/summaries/*"
}

resource "aws_lambda_permission" "api_documents" {
  statement_id  = "AllowHttpApiDocuments"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/GET/documents/*"
}

resource "aws_lambda_permission" "api_employees" {
  statement_id  = "AllowHttpApiEmployees"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/GET/employees"
}
