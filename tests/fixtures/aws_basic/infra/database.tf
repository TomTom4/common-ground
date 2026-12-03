resource "aws_db_instance" "main" {
  identifier     = "main"
  engine         = "postgres"
  engine_version = "16"
  instance_class = "db.m7g.large"
}

resource "aws_db_instance" "analytics" {
  identifier     = "analytics"
  engine         = "mysql"
  engine_version = "8.0"
  instance_class = "db.t4g.micro"
}

resource "aws_dynamodb_table" "events" {
  name         = "events"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "id"

  attribute {
    name = "id"
    type = "S"
  }
}
