terraform {
  required_version = ">= 1.6.0"

  required_providers {
    mongodbatlas = {
      source  = "mongodb/mongodbatlas"
      version = "~> 1.18"
    }
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}
