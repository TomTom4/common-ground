resource "aws_secretsmanager_secret" "stripe_api_key" {
  name = "stripe-api-key"
}
