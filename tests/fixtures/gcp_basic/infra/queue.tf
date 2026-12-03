# A queue: orders publishes jobs, billing pulls them.
resource "google_pubsub_topic" "jobs" {
  name = "jobs"
}

resource "google_pubsub_subscription" "jobs" {
  name  = "jobs"
  topic = google_pubsub_topic.jobs.id
}

resource "google_pubsub_topic_iam_member" "orders_sends_jobs" {
  topic  = google_pubsub_topic.jobs.id
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:${google_cloud_run_v2_service.orders.template[0].service_account}"
}

resource "google_pubsub_subscription_iam_member" "billing_pulls_jobs" {
  subscription = google_pubsub_subscription.jobs.id
  role         = "roles/pubsub.subscriber"
  member       = "serviceAccount:${google_cloud_run_v2_service.billing.template[0].service_account}"
}
