# Client-side app: a bucket serving static files, configured at runtime by config.json.
resource "aws_s3_bucket" "web" {
  bucket = "acme-web"
}

resource "aws_s3_bucket_website_configuration" "web" {
  bucket = aws_s3_bucket.web.id

  index_document {
    suffix = "index.html"
  }
}

resource "aws_s3_object" "web_config" {
  bucket  = aws_s3_bucket.web.id
  key     = "config.json"
  content = jsonencode({ ORDERS_URL = "http://${aws_ecs_service.orders.name}.internal:8080" })
}
