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
variable "kubernetes_version" {
  description = "Supported Yandex Managed Kubernetes version (REGULAR channel)"
  type        = string
  default     = "1.35"
}
variable "enable_gpu_nodes" {
  type    = bool
  default = false
}

resource "yandex_iam_service_account" "k8s_sa" {
  name        = "k8s-sa-${var.environment}"
  description = "Least-privilege SA for Managed Kubernetes cluster and nodes"
  folder_id   = var.folder_id
}

resource "yandex_resourcemanager_folder_iam_member" "k8s_agent" {
  folder_id = var.folder_id
  role      = "k8s.clusters.agent"
  member    = "serviceAccount:${yandex_iam_service_account.k8s_sa.id}"
}

resource "yandex_resourcemanager_folder_iam_member" "vpc_public_admin" {
  folder_id = var.folder_id
  role      = "vpc.publicAdmin"
  member    = "serviceAccount:${yandex_iam_service_account.k8s_sa.id}"
}

resource "yandex_resourcemanager_folder_iam_member" "cr_puller" {
  folder_id = var.folder_id
  role      = "container-registry.images.puller"
  member    = "serviceAccount:${yandex_iam_service_account.k8s_sa.id}"
}

resource "yandex_resourcemanager_folder_iam_member" "storage_viewer" {
  folder_id = var.folder_id
  role      = "storage.viewer"
  member    = "serviceAccount:${yandex_iam_service_account.k8s_sa.id}"
}

resource "yandex_resourcemanager_folder_iam_member" "kms_encrypter" {
  folder_id = var.folder_id
  role      = "kms.keys.encrypterDecrypter"
  member    = "serviceAccount:${yandex_iam_service_account.k8s_sa.id}"
}

resource "yandex_kms_symmetric_key" "k8s_kms" {
  name              = "k8s-kms-${var.environment}"
  default_algorithm = "AES_256"
  rotation_period   = "8760h"
}

resource "yandex_kubernetes_cluster" "credit_scoring" {
  name            = "credit-scoring-${var.environment}"
  network_id      = var.network_id
  release_channel = "REGULAR"

  master {
    version   = var.kubernetes_version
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

  depends_on = [
    yandex_resourcemanager_folder_iam_member.k8s_agent,
    yandex_resourcemanager_folder_iam_member.vpc_public_admin,
    yandex_resourcemanager_folder_iam_member.cr_puller,
    yandex_resourcemanager_folder_iam_member.storage_viewer,
    yandex_resourcemanager_folder_iam_member.kms_encrypter
  ]
}

resource "yandex_kubernetes_node_group" "cpu_nodes" {
  cluster_id = yandex_kubernetes_cluster.credit_scoring.id
  name       = "cpu-nodes-${var.environment}"
  version    = var.kubernetes_version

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

resource "yandex_kubernetes_node_group" "gpu_nodes" {
  count      = var.enable_gpu_nodes ? 1 : 0
  cluster_id = yandex_kubernetes_cluster.credit_scoring.id
  name       = "gpu-nodes-${var.environment}"
  version    = var.kubernetes_version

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
output "cluster_external_endpoint" { value = yandex_kubernetes_cluster.credit_scoring.master[0].external_v4_endpoint }
