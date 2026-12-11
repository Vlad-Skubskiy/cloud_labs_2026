output "api_base_url" {
  description = "Базова адреса API (стадія v1)"
  value       = aws_api_gateway_stage.v1.invoke_url
}

output "ingest_url" {
  description = "TARGET_URL для емулятора"
  value       = "${aws_api_gateway_stage.v1.invoke_url}/measurements"
}

output "docs_url" {
  description = "Swagger UI: Authorize -> значення terraform output -raw api_key"
  value       = "${aws_api_gateway_stage.v1.invoke_url}/docs"
}

output "history_url_example" {
  value = "${aws_api_gateway_stage.v1.invoke_url}/sensors/temp-kyiv-001/history?limit=5"
}

output "api_key" {
  description = "Значення для заголовка x-api-key: terraform output -raw api_key"
  value       = aws_api_gateway_api_key.emulator.value
  sensitive   = true
}

output "queue_url" {
  value = aws_sqs_queue.measurements.url
}

output "dlq_url" {
  value = aws_sqs_queue.measurements_dlq.url
}

output "db_endpoint" {
  value = aws_db_instance.postgres.address
}

output "dashboard_url" {
  value = "https://${var.aws_region}.console.aws.amazon.com/cloudwatch/home?region=${var.aws_region}#dashboards:name=${aws_cloudwatch_dashboard.pipeline.dashboard_name}"
}
