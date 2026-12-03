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
      env {
        name  = "SESSIONS_URL"
        value = "redis://${google_redis_instance.sessions.host}:${google_redis_instance.sessions.port}"
      }
      env {
        name  = "BILLING_URL" # calls billing
        value = google_cloud_run_v2_service.billing.uri
      }
      env {
        name  = "JOBS_TOPIC"
        value = google_pubsub_topic.jobs.id
      }
      env {
        name  = "ASSETS_BUCKET"
        value = google_storage_bucket.assets.name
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
      env {
        name = "STRIPE_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.stripe_api_key.secret_id
            version = "latest"
          }
        }
      }
      env {
        name  = "SENDGRID_URL"
        value = "https://api.sendgrid.com"
      }
      env {
        name  = "JOBS_SUBSCRIPTION"
        value = google_pubsub_subscription.jobs.id
      }
      env {
        name  = "EVENTS_MONGO_URI"
        value = mongodbatlas_advanced_cluster.events.connection_strings[0].standard_srv
      }
    }
    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.main.connection_name]
      }
    }
  }
}

resource "google_storage_bucket" "assets" {   # a private bucket: orders reads it
  name     = "acme-assets"
  location = "EU"
}

resource "google_storage_bucket_iam_member" "orders_reads_assets" {
  bucket = google_storage_bucket.assets.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_cloud_run_v2_service.orders.template[0].service_account}"
}
