terraform {
  required_providers {
    yandex = { source = "yandex-cloud/yandex" }
  }
}

variable "environment" { type = string }
variable "zone" { type = string }

resource "yandex_vpc_network" "vpc" {
  name = "credit-scoring-vpc-${var.environment}"
}

resource "yandex_vpc_subnet" "subnet" {
  name           = "credit-scoring-subnet-${var.environment}"
  zone           = var.zone
  network_id     = yandex_vpc_network.vpc.id
  v4_cidr_blocks = ["10.10.0.0/16"]
}

resource "yandex_vpc_security_group" "k8s_sg" {
  name       = "k8s-sg-${var.environment}"
  network_id = yandex_vpc_network.vpc.id

  ingress {
    protocol       = "TCP"
    description    = "Allow HTTPS/Ingress traffic"
    v4_cidr_blocks = ["0.0.0.0/0"]
    port           = 443
  }

  ingress {
    protocol       = "TCP"
    description    = "Allow HTTP traffic"
    v4_cidr_blocks = ["0.0.0.0/0"]
    port           = 80
  }

  ingress {
    protocol          = "ANY"
    description       = "Internal cluster communication"
    predefined_target = "self_security_group"
  }

  egress {
    protocol       = "ANY"
    description    = "Allow all outbound traffic"
    v4_cidr_blocks = ["0.0.0.0/0"]
  }
}

output "network_id" { value = yandex_vpc_network.vpc.id }
output "subnet_id" { value = yandex_vpc_subnet.subnet.id }
output "security_group_id" { value = yandex_vpc_security_group.k8s_sg.id }
