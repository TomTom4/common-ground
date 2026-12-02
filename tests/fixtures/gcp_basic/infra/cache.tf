resource "google_redis_instance" "sessions" {
  name           = "sessions"
  tier           = "BASIC"
  memory_size_gb = 1
  region         = "europe-west1"
  redis_version  = "REDIS_7_2"
}
