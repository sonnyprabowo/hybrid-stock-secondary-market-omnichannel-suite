resource "mongodbatlas_project" "workspaces" {
  name   = var.atlas_project_name
  org_id = var.atlas_org_id

  tags = {
    app         = "hybrid-stock-omnichannel-suite"
    plane       = "atlas-psc"
    environment = var.environment
  }
}

resource "mongodbatlas_advanced_cluster" "desktop_workspaces" {
  project_id                     = mongodbatlas_project.workspaces.id
  name                           = "${var.environment}-desktop-workspaces"
  cluster_type                   = "REPLICASET"
  termination_protection_enabled = var.atlas_deletion_protection
  backup_enabled                 = true
  pit_enabled                    = true

  replication_specs {
    region_configs {
      provider_name = "GCP"
      region_name   = "US_CENTRAL_1"
      priority      = 7

      electable_specs {
        instance_size = var.atlas_instance_size
        node_count    = 3
      }
    }
  }

  tags {
    key   = "app"
    value = "hybrid-stock-omnichannel-suite"
  }

  tags {
    key   = "plane"
    value = "atlas-psc"
  }

  tags {
    key   = "environment"
    value = var.environment
  }
}
