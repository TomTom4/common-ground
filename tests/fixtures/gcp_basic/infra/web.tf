# Client-side app: a bucket serving static files, configured at runtime by config.json.
resource "google_storage_bucket" "web" {
  name     = "acme-web"
  location = "EU"

  website {
    main_page_suffix = "index.html"
    not_found_page   = "index.html"
  }
}

resource "google_storage_bucket_object" "web_config" {
  bucket  = google_storage_bucket.web.name
  name    = "config.json"
  content = jsonencode({ ORDERS_URL = google_cloud_run_v2_service.orders.uri })
}
