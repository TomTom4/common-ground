provider "google" {
  project = var.project
  region  = "europe-west1"
}

variable "project" {}
