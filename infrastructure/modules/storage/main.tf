terraform {
  required_providers {
    yandex = { source = "yandex-cloud/yandex" }
  }
}

variable "environment" { type = string }
variable "folder_id" { type = string }

resource "yandex_iam_service_account" "storage_sa" {
  name      = "storage-sa-${var.environment}"
  folder_id = var.folder_id
}

resource "yandex_resourcemanager_folder_iam_member" "storage_admin" {
  folder_id = var.folder_id
  role      = "storage.admin"
  member    = "serviceAccount:${yandex_iam_service_account.storage_sa.id}"
}

resource "yandex_iam_service_account_static_access_key" "sa_static_key" {
  service_account_id = yandex_iam_service_account.storage_sa.id
  description        = "Static access key for DVC and MLflow S3"
}

resource "yandex_storage_bucket" "mlops_bucket" {
  bucket     = "credit-scoring-mlops-${var.environment}-bucket"
  access_key = yandex_iam_service_account_static_access_key.sa_static_key.access_key
  secret_key = yandex_iam_service_account_static_access_key.sa_static_key.secret_key
  force_destroy = var.environment != "production"

  versioning {
    enabled = true
  }
}

output "bucket_name" { value = yandex_storage_bucket.mlops_bucket.bucket }
