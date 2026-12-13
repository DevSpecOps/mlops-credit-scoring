terraform {
  required_version = ">= 1.5.0"
  required_providers {
    yandex = {
      source  = "yandex-cloud/yandex"
      version = "~> 0.105.0"
    }
  }

  # Remote State stored in S3-compatible Object Storage
  backend "s3" {
    endpoints = {
      s3 = "https://yandexcloud.net"
    }
    bucket                      = "credit-scoring-tfstate-bucket"
    region                      = "ru-central1"
    key                         = "production/terraform.tfstate"
    skip_region_validation      = true
    skip_credentials_validation = true
    skip_requesting_account_id  = true
    skip_s3_checksum            = true
  }
}

provider "yandex" {
  cloud_id  = var.cloud_id
  folder_id = var.folder_id
  zone      = var.zone
}

variable "cloud_id" { default = "b1g00000000000000000" }
variable "folder_id" { default = "b1g11111111111111111" }
variable "zone" { default = "ru-central1-a" }

module "network" {
  source      = "../../modules/network"
  environment = "production"
  zone        = var.zone
}

module "storage" {
  source      = "../../modules/storage"
  environment = "production"
  folder_id   = var.folder_id
}

module "kubernetes" {
  source            = "../../modules/kubernetes"
  environment       = "production"
  folder_id         = var.folder_id
  zone              = var.zone
  network_id        = module.network.network_id
  subnet_id         = module.network.subnet_id
  security_group_id = module.network.security_group_id
  enable_gpu_nodes  = true
}

module "monitoring" {
  source      = "../../modules/monitoring"
  environment = "production"
  folder_id   = var.folder_id
}
