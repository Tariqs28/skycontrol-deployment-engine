# GCP basic VM: network, subnet, firewall, compute instance, storage bucket
# Sample Terraform configuration for SKY CONTROL testing

terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

variable "project_id" {
  type    = string
  default = "your-gcp-project-id"
}

variable "region" {
  type    = string
  default = "europe-west3"
}

variable "machine_type" {
  type    = string
  default = "e2-micro"
}

resource "google_compute_network" "main" {
  name                    = "skycontrol-net"
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "main" {
  name          = "skycontrol-subnet"
  ip_cidr_range = "10.20.1.0/24"
  region        = var.region
  network       = google_compute_network.main.id
}

resource "google_compute_firewall" "https" {
  name    = "skycontrol-allow-https"
  network = google_compute_network.main.name

  allow {
    protocol = "tcp"
    ports    = ["443"]
  }

  source_ranges = ["0.0.0.0/0"]
}

resource "google_compute_instance" "vm" {
  name         = "skycontrol-vm"
  machine_type = var.machine_type
  zone         = "${var.region}-a"

  boot_disk {
    initialize_params {
      image = "ubuntu-os-cloud/ubuntu-2204-lts"
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.main.id
    access_config {}
  }
}

resource "google_storage_bucket" "assets" {
  name     = "skycontrol-assets-example"
  location = "EU"
}

output "vm_name" {
  value = google_compute_instance.vm.name
}
