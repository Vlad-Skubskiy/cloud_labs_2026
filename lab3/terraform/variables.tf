variable "aws_region" {
  type    = string
  default = "eu-north-1"
}

variable "project_name" {
  description = "Префікс імен ресурсів"
  type        = string
  default     = "sensors"
}

variable "alert_email" {
  description = "Email для сповіщень про повідомлення в DLQ. Порожньо - без підписки."
  type        = string
  default     = ""
}

# --- Приймання -------------------------------------------------------------

variable "api_rate_limit" {
  description = "Стала частота запитів на ключ (запитів/с). 3 датчики по 20 мс = 150 запитів/с."
  type        = number
  default     = 200
}

variable "api_burst_limit" {
  type    = number
  default = 400
}

variable "api_daily_quota" {
  description = "Денна квота запитів на ключ: захист безкоштовних лімітів від «забутого» емулятора"
  type        = number
  default     = 300000
}

# --- Черга і обробка -------------------------------------------------------

variable "queue_max_receive_count" {
  description = "Скільки разів SQS віддасть повідомлення функції, перш ніж перекласти його в DLQ"
  type        = number
  default     = 3
}

variable "processor_batch_size" {
  description = "Максимум повідомлень в одному виклику функції-обробника"
  type        = number
  default     = 100
}

variable "processor_batching_window_seconds" {
  description = "Скільки SQS-поллер накопичує пачку, перш ніж викликати функцію"
  type        = number
  default     = 1
}

variable "processor_max_concurrency" {
  description = "Максимум одночасних екземплярів обробника = максимум з'єднань до БД від обробника (2..1000)"
  type        = number
  default     = 3

  validation {
    condition     = var.processor_max_concurrency >= 2 && var.processor_max_concurrency <= 1000
    error_message = "processor_max_concurrency must be in [2, 1000] (SQS event source limit)."
  }
}

variable "processing_enabled" {
  description = "false - зупинити опитування черги (повідомлення накопичуються в SQS, функції не викликаються)"
  type        = bool
  default     = true
}

variable "lambda_architecture" {
  description = "arm64 дешевший за x86_64; залежності - чистий Python, тож підходять обидві"
  type        = string
  default     = "arm64"

  validation {
    condition     = contains(["arm64", "x86_64"], var.lambda_architecture)
    error_message = "lambda_architecture must be arm64 or x86_64."
  }
}

variable "log_retention_days" {
  type    = number
  default = 7
}

# --- База даних ------------------------------------------------------------

variable "db_instance_class" {
  description = "db.t4g.micro / db.t3.micro входять у безкоштовний рівень RDS"
  type        = string
  default     = "db.t4g.micro"
}

variable "db_engine_version" {
  type    = string
  default = "16"
}
