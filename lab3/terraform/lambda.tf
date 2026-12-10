locals {
  lambda_runtime = "python3.12"

  db_env = {
    DB_HOST       = aws_db_instance.postgres.address
    DB_PORT       = tostring(aws_db_instance.postgres.port)
    DB_NAME       = aws_db_instance.postgres.db_name
    DB_SECRET_ARN = local.db_secret_arn
    DB_SSL_CA     = "/opt/rds-ca/global-bundle.pem" # із шару
    LOG_LEVEL     = "INFO"
  }

  functions = {
    processor = { handler = "processor.handler", timeout = 30, memory = 256 }
    history   = { handler = "history.handler", timeout = 10, memory = 256 }
    migrate   = { handler = "migrate.handler", timeout = 60, memory = 128 }
  }
}

# --- IAM -------------------------------------------------------------------

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  for_each           = local.functions
  name               = "${var.project_name}-${each.key}-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

# журнали CloudWatch + створення ENI у VPC
resource "aws_iam_role_policy_attachment" "lambda_vpc" {
  for_each   = local.functions
  role       = aws_iam_role.lambda[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}

resource "aws_iam_role_policy" "read_db_secret" {
  for_each = local.functions
  name     = "read-db-secret"
  role     = aws_iam_role.lambda[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue"]
      Resource = local.db_secret_arn
    }]
  })
}

# лише обробник читає чергу
resource "aws_iam_role_policy" "processor_sqs" {
  name = "consume-measurements"
  role = aws_iam_role.lambda["processor"].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "sqs:ReceiveMessage",
        "sqs:DeleteMessage",
        "sqs:ChangeMessageVisibility",
        "sqs:GetQueueAttributes",
      ]
      Resource = aws_sqs_queue.measurements.arn
    }]
  })
}

# --- Функції ---------------------------------------------------------------

resource "aws_cloudwatch_log_group" "lambda" {
  for_each          = local.functions
  name              = "/aws/lambda/${var.project_name}-${each.key}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "fn" {
  for_each      = local.functions
  function_name = "${var.project_name}-${each.key}"
  role          = aws_iam_role.lambda[each.key].arn
  runtime       = local.lambda_runtime
  architectures = [var.lambda_architecture]
  handler       = each.value.handler
  timeout       = each.value.timeout
  memory_size   = each.value.memory

  filename         = data.archive_file.code.output_path
  source_code_hash = data.archive_file.code.output_base64sha256
  layers           = [aws_lambda_layer_version.deps.arn]

  vpc_config {
    subnet_ids         = aws_subnet.private[*].id
    security_group_ids = [aws_security_group.lambda.id]
  }

  environment {
    variables = local.db_env
  }

  depends_on = [
    aws_cloudwatch_log_group.lambda,
    aws_iam_role_policy_attachment.lambda_vpc,
    aws_iam_role_policy.read_db_secret,
  ]
}

# зручні імена для решти конфігурації
locals {
  processor_fn = aws_lambda_function.fn["processor"]
  history_fn   = aws_lambda_function.fn["history"]
  migrate_fn   = aws_lambda_function.fn["migrate"]
}

# Схема БД: виклик migrate при кожній зміні schema.sql або коду функцій.
resource "aws_lambda_invocation" "migrate" {
  function_name = local.migrate_fn.function_name
  input         = jsonencode({ schema_sha1 = filesha1("${local.functions_dir}/src/schema.sql") })

  triggers = {
    schema = filesha1("${local.functions_dir}/src/schema.sql")
    code   = data.archive_file.code.output_base64sha256
  }

  depends_on = [aws_vpc_endpoint.secretsmanager, aws_db_instance.postgres]
}

# Тригер: нові повідомлення в черзі -> обробник.
resource "aws_lambda_event_source_mapping" "measurements" {
  event_source_arn                   = aws_sqs_queue.measurements.arn
  function_name                      = local.processor_fn.arn
  enabled                            = var.processing_enabled
  batch_size                         = var.processor_batch_size
  maximum_batching_window_in_seconds = var.processor_batching_window_seconds
  function_response_types            = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = var.processor_max_concurrency
  }

  # спершу таблиця, потім обробка
  depends_on = [aws_lambda_invocation.migrate, aws_iam_role_policy.processor_sqs]
}
