# REST API (API Gateway v1): єдиний варіант API Gateway, який має водночас
#   * API-ключі в заголовку x-api-key + usage plan (throttling, квота),
#   * валідацію тіла запиту за JSON Schema (400 без виклику бекенду),
#   * пряму AWS-інтеграцію з SQS SendMessage (без коду в приймачі).
#
#   POST /measurements                    -> SQS (пряма інтеграція)
#   GET  /sensors/{sensor_id}/history     -> Lambda history (proxy)
#   GET  /docs, /openapi.json             -> Swagger UI (MOCK, див. docs.tf)

resource "aws_api_gateway_rest_api" "sensors" {
  name           = "${var.project_name}-api"
  description    = "Sensor measurements: ingest to SQS and read history"
  api_key_source = "HEADER"

  endpoint_configuration {
    types = ["REGIONAL"]
  }
}

# --- Схема повідомлення ----------------------------------------------------

locals {
  sensor_types = ["temperature", "humidity", "light"]

  measurement_schema = {
    "$schema"            = "http://json-schema.org/draft-04/schema#"
    title                = "Measurement"
    type                 = "object"
    additionalProperties = false
    required             = ["sensor_id", "sensor_type", "value", "unit", "location", "measured_at"]
    properties = {
      sensor_id   = { type = "string", pattern = "^[A-Za-z0-9_.:-]{1,64}$" }
      sensor_type = { type = "string", enum = local.sensor_types }
      value       = { type = "number" }
      unit        = { type = "string", minLength = 1, maxLength = 16 }
      location = {
        type                 = "object"
        additionalProperties = false
        required             = ["lat", "lon"]
        properties = {
          lat = { type = "number", minimum = -90, maximum = 90 }
          lon = { type = "number", minimum = -180, maximum = 180 }
        }
      }
      measured_at = {
        type    = "string"
        pattern = "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]{1,6})?Z$"
      }
    }
  }
}

resource "aws_api_gateway_model" "measurement" {
  rest_api_id  = aws_api_gateway_rest_api.sensors.id
  name         = "Measurement"
  content_type = "application/json"
  schema       = jsonencode(local.measurement_schema)
}

resource "aws_api_gateway_request_validator" "body" {
  rest_api_id           = aws_api_gateway_rest_api.sensors.id
  name                  = "validate-body"
  validate_request_body = true
}

resource "aws_api_gateway_request_validator" "params" {
  rest_api_id                 = aws_api_gateway_rest_api.sensors.id
  name                        = "validate-params"
  validate_request_parameters = true
}

# --- POST /measurements -> SQS ---------------------------------------------

resource "aws_api_gateway_resource" "measurements" {
  rest_api_id = aws_api_gateway_rest_api.sensors.id
  parent_id   = aws_api_gateway_rest_api.sensors.root_resource_id
  path_part   = "measurements"
}

resource "aws_api_gateway_method" "post_measurement" {
  rest_api_id          = aws_api_gateway_rest_api.sensors.id
  resource_id          = aws_api_gateway_resource.measurements.id
  http_method          = "POST"
  authorization        = "NONE"
  api_key_required     = true
  request_validator_id = aws_api_gateway_request_validator.body.id
  request_models       = { "application/json" = aws_api_gateway_model.measurement.name }
}

data "aws_iam_policy_document" "apigw_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["apigateway.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "apigw_sqs" {
  name               = "${var.project_name}-apigw-sqs-role"
  assume_role_policy = data.aws_iam_policy_document.apigw_assume.json
}

resource "aws_iam_role_policy" "apigw_sqs" {
  name = "send-to-measurements-queue"
  role = aws_iam_role.apigw_sqs.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["sqs:SendMessage"]
      Resource = aws_sqs_queue.measurements.arn
    }]
  })
}

locals {
  # Тіло запиту йде в чергу без змін; sensor_type дублюється в атрибут повідомлення
  # (можна фільтрувати/маршрутизувати, не розбираючи тіло), requestId - для трасування.
  sqs_request_template = join("&", [
    "Action=SendMessage",
    "MessageBody=$util.urlEncode($input.body)",
    "MessageAttribute.1.Name=sensor_type",
    "MessageAttribute.1.Value.DataType=String",
    "MessageAttribute.1.Value.StringValue=$util.urlEncode($input.path('$.sensor_type'))",
    "MessageAttribute.2.Name=api_request_id",
    "MessageAttribute.2.Value.DataType=String",
    "MessageAttribute.2.Value.StringValue=$context.requestId",
  ])
}

resource "aws_api_gateway_integration" "post_measurement_sqs" {
  rest_api_id             = aws_api_gateway_rest_api.sensors.id
  resource_id             = aws_api_gateway_resource.measurements.id
  http_method             = aws_api_gateway_method.post_measurement.http_method
  type                    = "AWS"
  integration_http_method = "POST"
  uri                     = "arn:aws:apigateway:${var.aws_region}:sqs:path/${data.aws_caller_identity.current.account_id}/${aws_sqs_queue.measurements.name}"
  credentials             = aws_iam_role.apigw_sqs.arn
  passthrough_behavior    = "NEVER" # інший Content-Type -> 415, у чергу не потрапляє

  request_parameters = {
    "integration.request.header.Content-Type" = "'application/x-www-form-urlencoded'"
    "integration.request.header.Accept"       = "'application/json'"
  }
  request_templates = {
    "application/json" = local.sqs_request_template
  }
}

resource "aws_api_gateway_method_response" "post_202" {
  rest_api_id     = aws_api_gateway_rest_api.sensors.id
  resource_id     = aws_api_gateway_resource.measurements.id
  http_method     = aws_api_gateway_method.post_measurement.http_method
  status_code     = "202"
  response_models = { "application/json" = "Empty" }
}

resource "aws_api_gateway_method_response" "post_502" {
  rest_api_id     = aws_api_gateway_rest_api.sensors.id
  resource_id     = aws_api_gateway_resource.measurements.id
  http_method     = aws_api_gateway_method.post_measurement.http_method
  status_code     = "502"
  response_models = { "application/json" = "Error" }
}

resource "aws_api_gateway_integration_response" "post_202" {
  rest_api_id = aws_api_gateway_rest_api.sensors.id
  resource_id = aws_api_gateway_resource.measurements.id
  http_method = aws_api_gateway_method.post_measurement.http_method
  status_code = aws_api_gateway_method_response.post_202.status_code
  # без selection_pattern - відповідь за замовчуванням (SQS відповів 200)

  response_templates = {
    "application/json" = <<-EOT
      {"message_id": "$input.path('$.SendMessageResponse.SendMessageResult.MessageId')", "status": "queued", "request_id": "$context.requestId"}
    EOT
  }

  depends_on = [aws_api_gateway_integration.post_measurement_sqs]
}

resource "aws_api_gateway_integration_response" "post_502" {
  rest_api_id       = aws_api_gateway_rest_api.sensors.id
  resource_id       = aws_api_gateway_resource.measurements.id
  http_method       = aws_api_gateway_method.post_measurement.http_method
  status_code       = aws_api_gateway_method_response.post_502.status_code
  selection_pattern = "[45]\\d{2}" # SQS повернув помилку

  response_templates = {
    "application/json" = <<-EOT
      {"error": "queue_unavailable", "message": "measurement was not accepted, retry later", "request_id": "$context.requestId"}
    EOT
  }

  depends_on = [aws_api_gateway_integration.post_measurement_sqs]
}

# --- GET /sensors/{sensor_id}/history -> Lambda ----------------------------

resource "aws_api_gateway_resource" "sensors" {
  rest_api_id = aws_api_gateway_rest_api.sensors.id
  parent_id   = aws_api_gateway_rest_api.sensors.root_resource_id
  path_part   = "sensors"
}

resource "aws_api_gateway_resource" "sensor" {
  rest_api_id = aws_api_gateway_rest_api.sensors.id
  parent_id   = aws_api_gateway_resource.sensors.id
  path_part   = "{sensor_id}"
}

resource "aws_api_gateway_resource" "history" {
  rest_api_id = aws_api_gateway_rest_api.sensors.id
  parent_id   = aws_api_gateway_resource.sensor.id
  path_part   = "history"
}

resource "aws_api_gateway_method" "get_history" {
  rest_api_id          = aws_api_gateway_rest_api.sensors.id
  resource_id          = aws_api_gateway_resource.history.id
  http_method          = "GET"
  authorization        = "NONE"
  api_key_required     = true
  request_validator_id = aws_api_gateway_request_validator.params.id

  request_parameters = {
    "method.request.path.sensor_id"    = true
    "method.request.querystring.from"  = false
    "method.request.querystring.to"    = false
    "method.request.querystring.limit" = false
  }
}

resource "aws_api_gateway_integration" "get_history_lambda" {
  rest_api_id             = aws_api_gateway_rest_api.sensors.id
  resource_id             = aws_api_gateway_resource.history.id
  http_method             = aws_api_gateway_method.get_history.http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = local.history_fn.invoke_arn
}

resource "aws_lambda_permission" "apigw_history" {
  statement_id  = "AllowApiGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = local.history_fn.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.sensors.execution_arn}/*/GET/sensors/*/history"
}

# --- Відповіді шлюзу з JSON-тілом ------------------------------------------

locals {
  gateway_responses = {
    BAD_REQUEST_BODY = {
      status = "400"
      body   = "{\"error\": \"validation_failed\", \"message\": $context.error.messageString, \"details\": \"$context.error.validationErrorString\", \"request_id\": \"$context.requestId\"}"
    }
    BAD_REQUEST_PARAMETERS = {
      status = "400"
      body   = "{\"error\": \"bad_request\", \"message\": $context.error.messageString, \"details\": \"$context.error.validationErrorString\", \"request_id\": \"$context.requestId\"}"
    }
    INVALID_API_KEY = {
      status = "403"
      body   = "{\"error\": \"forbidden\", \"message\": \"missing or invalid x-api-key\", \"request_id\": \"$context.requestId\"}"
    }
    MISSING_AUTHENTICATION_TOKEN = { # так API Gateway відповідає на неіснуючий шлях
      status = "404"
      body   = "{\"error\": \"not_found\", \"message\": \"no such route\", \"request_id\": \"$context.requestId\"}"
    }
    UNSUPPORTED_MEDIA_TYPE = {
      status = "415"
      body   = "{\"error\": \"unsupported_media_type\", \"message\": \"use Content-Type: application/json\", \"request_id\": \"$context.requestId\"}"
    }
  }
}

resource "aws_api_gateway_gateway_response" "json" {
  for_each      = local.gateway_responses
  rest_api_id   = aws_api_gateway_rest_api.sensors.id
  response_type = each.key
  status_code   = each.value.status

  response_templates = {
    "application/json" = each.value.body
  }
}

# --- Розгортання, стадія, ключ ---------------------------------------------

resource "aws_api_gateway_deployment" "main" {
  rest_api_id = aws_api_gateway_rest_api.sensors.id

  triggers = {
    redeployment = sha1(jsonencode([
      aws_api_gateway_method.static,
      aws_api_gateway_integration.static,
      aws_api_gateway_integration_response.static,
      aws_api_gateway_model.measurement.schema,
      aws_api_gateway_method.post_measurement,
      aws_api_gateway_integration.post_measurement_sqs,
      aws_api_gateway_integration_response.post_202,
      aws_api_gateway_integration_response.post_502,
      aws_api_gateway_method.get_history,
      aws_api_gateway_integration.get_history_lambda,
      aws_api_gateway_gateway_response.json,
    ]))
  }

  lifecycle {
    create_before_destroy = true
  }

  depends_on = [
    aws_api_gateway_integration_response.post_202,
    aws_api_gateway_integration_response.post_502,
    aws_api_gateway_integration.get_history_lambda,
    aws_api_gateway_integration_response.static,
  ]
}

locals {
  api_stage_name = "v1"
}

resource "aws_api_gateway_stage" "v1" {
  rest_api_id   = aws_api_gateway_rest_api.sensors.id
  deployment_id = aws_api_gateway_deployment.main.id
  stage_name    = local.api_stage_name
}

resource "aws_api_gateway_method_settings" "all" {
  rest_api_id = aws_api_gateway_rest_api.sensors.id
  stage_name  = aws_api_gateway_stage.v1.stage_name
  method_path = "*/*"

  settings {
    metrics_enabled        = true
    throttling_rate_limit  = var.api_rate_limit
    throttling_burst_limit = var.api_burst_limit
  }
}

resource "random_password" "api_key" {
  length  = 40
  special = false
}

resource "aws_api_gateway_api_key" "emulator" {
  name  = "${var.project_name}-emulator"
  value = random_password.api_key.result
}

resource "aws_api_gateway_usage_plan" "emulator" {
  name = "${var.project_name}-emulator-plan"

  api_stages {
    api_id = aws_api_gateway_rest_api.sensors.id
    stage  = aws_api_gateway_stage.v1.stage_name
  }

  throttle_settings {
    rate_limit  = var.api_rate_limit
    burst_limit = var.api_burst_limit
  }

  quota_settings {
    limit  = var.api_daily_quota
    period = "DAY"
  }
}

resource "aws_api_gateway_usage_plan_key" "emulator" {
  key_id        = aws_api_gateway_api_key.emulator.id
  key_type      = "API_KEY"
  usage_plan_id = aws_api_gateway_usage_plan.emulator.id
}
