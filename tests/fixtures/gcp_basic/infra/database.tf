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

resource "google_firestore_database" "events" {
  name        = "events"
  location_id = "europe-west1"
  type        = "FIRESTORE_NATIVE"
}
