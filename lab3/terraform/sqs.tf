resource "aws_sqs_queue" "measurements_dlq" {
  name                      = "${var.project_name}-measurements-dlq"
  message_retention_seconds = 1209600 # 14 днів на розбір
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "measurements" {
  name = "${var.project_name}-measurements"

  # AWS рекомендує visibility timeout >= 6 x timeout функції-обробника
  visibility_timeout_seconds = 6 * local.functions["processor"].timeout
  message_retention_seconds  = 345600 # 4 дні
  receive_wait_time_seconds  = 20
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.measurements_dlq.arn
    maxReceiveCount     = var.queue_max_receive_count
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "dlq" {
  queue_url = aws_sqs_queue.measurements_dlq.id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.measurements.arn]
  })
}
