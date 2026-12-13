terraform {
  required_providers {
    yandex = { source = "yandex-cloud/yandex" }
  }
}

variable "environment" { type = string }
variable "folder_id" { type = string }

resource "yandex_logging_group" "k8s_logs" {
  name             = "credit-scoring-logs-${var.environment}"
  folder_id        = var.folder_id
  retention_period = "168h"
}

output "log_group_id" { value = yandex_logging_group.k8s_logs.id }
