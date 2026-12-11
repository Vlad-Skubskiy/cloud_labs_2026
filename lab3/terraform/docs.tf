# Swagger UI для ручної перевірки API з браузера:
#   GET /docs          -> HTML зі Swagger UI (статичні файли UI - з CDN unpkg)
#   GET /openapi.json  -> специфікація OpenAPI 3.0, зібрана з тієї ж JSON Schema,
#                         за якою шлюз валідує POST /measurements
#
# Обидва маршрути - MOCK-інтеграції API Gateway: жодної Lambda, жодних викликів бекенду,
# ключ не потрібен. Сторінка і API на одному домені, тому CORS не потрібен і «Try it out»
# працює. Ключ вводиться кнопкою Authorize (заголовок x-api-key).
#
# Обидва тіла віддаються як шаблони відображення (VTL), тому в них немає символів «$» перед
# ідентифікаторами і «#» перед словами: VTL сприйняв би їх як змінні й директиви.

locals {
  measurement_examples = {
    temperature = {
      summary = "temperature, 202"
      value = {
        sensor_id = "temp-kyiv-001", sensor_type = "temperature", value = 21.5, unit = "C"
        location  = { lat = 50.4501, lon = 30.5234 }, measured_at = "2026-12-11T10:00:00.000Z"
      }
    }
    humidity = {
      summary = "humidity, 202"
      value = {
        sensor_id = "hum-lviv-001", sensor_type = "humidity", value = 63.2, unit = "%"
        location  = { lat = 49.8397, lon = 24.0297 }, measured_at = "2026-12-11T10:00:00.000Z"
      }
    }
    light = {
      summary = "light, 202"
      value = {
        sensor_id = "light-odesa-001", sensor_type = "light", value = 540, unit = "lx"
        location  = { lat = 46.4825, lon = 30.7233 }, measured_at = "2026-12-11T10:00:00.000Z"
      }
    }
    anomaly = {
      summary = "temperature spike, 202, stored with status anomaly/out_of_range"
      value = {
        sensor_id = "temp-kyiv-001", sensor_type = "temperature", value = 95, unit = "C"
        location  = { lat = 50.4501, lon = 30.5234 }, measured_at = "2026-12-11T10:00:00.050Z"
      }
    }
    unknown_unit = {
      summary = "unit R: 202 from the gateway, processor fails, message ends up in the DLQ"
      value = {
        sensor_id = "temp-kyiv-001", sensor_type = "temperature", value = 300, unit = "R"
        location  = { lat = 50.4501, lon = 30.5234 }, measured_at = "2026-12-11T10:05:00.000Z"
      }
    }
    invalid = {
      summary = "missing fields, 400 validation_failed"
      value   = { sensor_id = "temp-kyiv-001", sensor_type = "pressure" }
    }
  }

  error_schema = {
    type = "object"
    properties = {
      error      = { type = "string" }
      message    = { type = "string" }
      details    = { type = "string" }
      request_id = { type = "string" }
    }
  }

  error_response = {
    content = { "application/json" = { schema = local.error_schema } }
  }

  history_item_schema = {
    type = "object"
    properties = {
      sensor_id    = { type = "string" }
      sensor_type  = { type = "string", enum = local.sensor_types }
      measured_at  = { type = "string", format = "date-time" }
      value        = { type = "number" }
      unit         = { type = "string" }
      normalized   = { type = "object", properties = { value = { type = "number" }, unit = { type = "string" } } }
      location     = { type = "object", properties = { lat = { type = "number" }, lon = { type = "number" } } }
      delta        = { type = "number", nullable = true }
      status       = { type = "string", example = "ok" }
      reason       = { type = "string", nullable = true }
      extra        = { type = "object" }
      processed_at = { type = "string", format = "date-time" }
    }
  }

  openapi_spec = {
    openapi = "3.0.3"
    info = {
      title       = "Sensors API"
      version     = "1.0"
      description = "Lab 3: ingest to SQS and measurement history. Press Authorize and enter the key from: terraform output -raw api_key"
    }
    # відносна адреса: розв'язується від домену, з якого завантажено специфікацію
    servers  = [{ url = "/${local.api_stage_name}" }]
    security = [{ api_key = [] }]
    components = {
      securitySchemes = {
        api_key = { type = "apiKey", in = "header", name = "x-api-key" }
      }
    }
    paths = {
      "/measurements" = {
        post = {
          summary     = "Put one measurement into the queue (no processing)"
          operationId = "postMeasurement"
          requestBody = {
            required = true
            content = {
              "application/json" = {
                schema   = { for k, v in local.measurement_schema : k => v if k != "$schema" }
                examples = local.measurement_examples
              }
            }
          }
          responses = {
            "202" = {
              description = "Queued"
              content = {
                "application/json" = {
                  schema = {
                    type = "object"
                    properties = {
                      message_id = { type = "string" }
                      status     = { type = "string", example = "queued" }
                      request_id = { type = "string" }
                    }
                  }
                }
              }
            }
            "400" = merge(local.error_response, { description = "Validation failed" })
            "403" = merge(local.error_response, { description = "Missing or invalid x-api-key" })
            "415" = merge(local.error_response, { description = "Content-Type is not application/json" })
            "502" = merge(local.error_response, { description = "Queue unavailable" })
          }
        }
      }
      "/sensors/{sensor_id}/history" = {
        get = {
          summary     = "Measurements of a sensor, newest first"
          operationId = "getHistory"
          parameters = [
            {
              name   = "sensor_id", in = "path", required = true
              schema = { type = "string", enum = ["temp-kyiv-001", "hum-lviv-001", "light-odesa-001"] }
            },
            {
              name        = "from", in = "query", required = false
              description = "ISO 8601, default: to minus 24 h"
              schema      = { type = "string", format = "date-time" }
            },
            {
              name        = "to", in = "query", required = false
              description = "ISO 8601, default: now"
              schema      = { type = "string", format = "date-time" }
            },
            {
              name   = "limit", in = "query", required = false
              schema = { type = "integer", minimum = 1, maximum = 1000, default = 100 }
            },
          ]
          responses = {
            "200" = {
              description = "Array of measurements, reverse chronological order"
              content = {
                "application/json" = { schema = { type = "array", items = local.history_item_schema } }
              }
            }
            "400" = merge(local.error_response, { description = "Bad parameters" })
            "403" = merge(local.error_response, { description = "Missing or invalid x-api-key" })
            "500" = merge(local.error_response, { description = "Database error" })
          }
        }
      }
    }
  }

  swagger_ui_html = <<-EOT
    <!DOCTYPE html>
    <html lang="en">
    <head>
      <meta charset="utf-8">
      <title>Sensors API</title>
      <link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css">
    </head>
    <body>
      <div id="swagger-ui"></div>
      <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js" crossorigin></script>
      <script>
        window.onload = function () {
          window.ui = SwaggerUIBundle({
            url: window.location.pathname.split('/docs')[0] + '/openapi.json',
            domNode: document.getElementById('swagger-ui'),
            persistAuthorization: true,
            tryItOutEnabled: true,
            displayRequestDuration: true
          });
        };
      </script>
    </body>
    </html>
  EOT

  static_routes = {
    docs = {
      path         = "docs"
      content_type = "text/html"
      body         = local.swagger_ui_html
    }
    openapi = {
      path         = "openapi.json"
      content_type = "application/json"
      body         = jsonencode(local.openapi_spec)
    }
  }
}

resource "aws_api_gateway_resource" "static" {
  for_each    = local.static_routes
  rest_api_id = aws_api_gateway_rest_api.sensors.id
  parent_id   = aws_api_gateway_rest_api.sensors.root_resource_id
  path_part   = each.value.path
}

resource "aws_api_gateway_method" "static" {
  for_each         = local.static_routes
  rest_api_id      = aws_api_gateway_rest_api.sensors.id
  resource_id      = aws_api_gateway_resource.static[each.key].id
  http_method      = "GET"
  authorization    = "NONE"
  api_key_required = false
}

resource "aws_api_gateway_integration" "static" {
  for_each    = local.static_routes
  rest_api_id = aws_api_gateway_rest_api.sensors.id
  resource_id = aws_api_gateway_resource.static[each.key].id
  http_method = aws_api_gateway_method.static[each.key].http_method
  type        = "MOCK"

  request_templates = {
    "application/json" = "{\"statusCode\": 200}"
  }
}

resource "aws_api_gateway_method_response" "static" {
  for_each    = local.static_routes
  rest_api_id = aws_api_gateway_rest_api.sensors.id
  resource_id = aws_api_gateway_resource.static[each.key].id
  http_method = aws_api_gateway_method.static[each.key].http_method
  status_code = "200"

  response_parameters = {
    "method.response.header.Content-Type" = true
  }
}

resource "aws_api_gateway_integration_response" "static" {
  for_each    = local.static_routes
  rest_api_id = aws_api_gateway_rest_api.sensors.id
  resource_id = aws_api_gateway_resource.static[each.key].id
  http_method = aws_api_gateway_method.static[each.key].http_method
  status_code = aws_api_gateway_method_response.static[each.key].status_code

  response_parameters = {
    "method.response.header.Content-Type" = "'${each.value.content_type}'"
  }

  # шаблон обирається за заголовком Accept клієнта; той самий вміст під обома типами,
  # щоб і браузер (Accept: text/html), і curl (*/*) отримали те саме
  response_templates = {
    "application/json" = each.value.body
    "text/html"        = each.value.body
  }

  depends_on = [aws_api_gateway_integration.static]
}
