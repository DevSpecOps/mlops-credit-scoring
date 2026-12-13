terraform {
  required_providers {
    yandex = { source = "yandex-cloud/yandex" }
  }
}

variable "environment" { type = string }
variable "folder_id" { type = string }
variable "zone" { type = string }
variable "network_id" { type = string }
variable "subnet_id" { type = string }
variable "security_group_id" { type = string }
variable "enable_gpu_nodes" {
  type    = bool
  default = false
}

resource "yandex_iam_service_account" "k8s_sa" {
  name      = "k8s-sa-${var.environment}"
  folder_id = var.folder_id
}

resource "yandex_resourcemanager_folder_iam_member" "k8s_editor" {
  folder_id = var.folder_id
  role      = "editor"
  member    = "serviceAccount:${yandex_iam_service_account.k8s_sa.id}"
}

resource "yandex_kms_symmetric_key" "k8s_kms" {
  name              = "k8s-kms-${var.environment}"
  default_algorithm = "AES_256"
  rotation_period   = "8760h"
}

resource "yandex_kubernetes_cluster" "credit_scoring" {
  name       = "credit-scoring-${var.environment}"
  network_id = var.network_id

  master {
    version   = "1.28"
    public_ip = true
    master_location {
      zone      = var.zone
      subnet_id = var.subnet_id
    }
    security_group_ids = [var.security_group_id]
  }

  service_account_id      = yandex_iam_service_account.k8s_sa.id
  node_service_account_id = yandex_iam_service_account.k8s_sa.id

  kms_provider {
    key_id = yandex_kms_symmetric_key.k8s_kms.id
  }

  depends_on = [yandex_resourcemanager_folder_iam_member.k8s_editor]
}

# CPU Node Group for inference API and system workloads
resource "yandex_kubernetes_node_group" "cpu_nodes" {
  cluster_id = yandex_kubernetes_cluster.credit_scoring.id
  name       = "cpu-nodes-${var.environment}"

  instance_template {
    platform_id = "standard-v3"
    resources {
      memory = 8
      cores  = 4
    }
    boot_disk {
      type = "network-ssd"
      size = 64
    }
    scheduling_policy {
      preemptible = var.environment != "production"
    }
    network_interface {
      subnet_ids         = [var.subnet_id]
      security_group_ids = [var.security_group_id]
      nat                = true
    }
  }

  scale_policy {
    auto_scale {
      min     = var.environment == "production" ? 2 : 1
      max     = 6
      initial = var.environment == "production" ? 2 : 1
    }
  }
}

# GPU Node Group for heavy model retraining workloads
resource "yandex_kubernetes_node_group" "gpu_nodes" {
  count      = var.enable_gpu_nodes ? 1 : 0
  cluster_id = yandex_kubernetes_cluster.credit_scoring.id
  name       = "gpu-nodes-${var.environment}"

  instance_template {
    platform_id = "gpu-standard-v3"
    resources {
      memory = 32
      cores  = 8
      gpus   = 1
    }
    boot_disk {
      type = "network-ssd"
      size = 100
    }
    scheduling_policy {
      preemptible = true
    }
    network_interface {
      subnet_ids         = [var.subnet_id]
      security_group_ids = [var.security_group_id]
      nat                = true
    }
  }

  scale_policy {
    auto_scale {
      min     = 0
      max     = 2
      initial = 0
    }
  }
}

output "cluster_id" { value = yandex_kubernetes_cluster.credit_scoring.id }
