resource "google_sql_database_instance" "main" {
  name             = "main"
  database_version = "POSTGRES_16"
  region           = "europe-west1"
  settings {
    tier = "db-custom-2-7680"
  }
}

resource "google_sql_database_instance" "analytics" {
  name             = "analytics"
  database_version = "MYSQL_8_0"
  region           = "europe-west1"
  settings {
    tier = "db-f1-micro"
  }
}

resource "mongodbatlas_advanced_cluster" "events" {
  project_id   = var.atlas_project_id
  name         = "events"
  cluster_type = "REPLICASET"

  replication_specs {
    region_configs {
      provider_name = "GCP"
      region_name   = "WESTERN_EUROPE"
      priority      = 7

      electable_specs {
        instance_size = "M30"
        node_count    = 3
      }
    }
  }
}
