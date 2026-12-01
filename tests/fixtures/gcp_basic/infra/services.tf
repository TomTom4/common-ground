# Hand-written on purpose: comments, odd spacing, unrelated resources.
resource "google_cloud_run_v2_service" "orders" {
  name     = "orders"
  location = "europe-west1"
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    scaling {
      min_instance_count = 1
      max_instance_count = 10
    }
    containers {
      image = "europe-docker.pkg.dev/acme/orders:latest"
      env {
        name  = "DB_CONNECTION"
        value = google_sql_database_instance.main.connection_name
      }
    }
  }
}

resource "google_cloud_run_v2_service" "billing" {
  name     = "billing"
  location = "europe-west1"
  ingress  = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  template {
    containers {
      image = "europe-docker.pkg.dev/acme/billing:latest"
    }
    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.main.connection_name]
      }
    }
  }
}

resource "google_storage_bucket" "assets" {   # not a level 1 concept yet: ignored
  name     = "acme-assets"
  location = "EU"
}
