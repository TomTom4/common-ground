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
