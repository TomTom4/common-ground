# Hand-written on purpose: comments, odd spacing, unrelated resources.
resource "aws_ecs_service" "orders" {
  name            = "orders"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.orders.arn
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = var.subnets
    assign_public_ip = true
  }
}

resource "aws_ecs_task_definition" "orders" {
  family                   = "orders"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  container_definitions = jsonencode([{
    name        = "orders"
    image       = "acme/orders:latest"
    environment = [for k, v in local.orders_env : { name = k, value = v }]
  }])
}

resource "aws_appautoscaling_target" "orders" {
  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/main/orders"
  min_capacity       = 1
  max_capacity       = 10
}

locals {
  orders_env = {
    DB_CONNECTION = aws_db_instance.main.endpoint
    BILLING_URL   = "http://${aws_ecs_service.billing.name}.internal:8080" # calls billing
    SESSIONS_URL  = "redis://${aws_elasticache_cluster.sessions.cache_nodes[0].address}:6379"
  }
}

resource "aws_ecs_service" "billing" {
  name            = "billing"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.billing.arn
  network_configuration {
    subnets = var.subnets
  }
}

resource "aws_ecs_task_definition" "billing" {
  family = "billing"
  container_definitions = jsonencode([{
    name  = "billing"
    image = "acme/billing:latest"
    environment = [
      { name = "DATABASE_HOST", value = aws_db_instance.main.address },
      { name = "SENDGRID_URL", value = "https://api.sendgrid.com" },
      { name = "EVENTS_TABLE", value = aws_dynamodb_table.events.name },
    ]
    secrets = [{ name = "STRIPE_API_KEY", valueFrom = aws_secretsmanager_secret.stripe_api_key.arn }]
  }])
}

resource "aws_appautoscaling_target" "billing" {
  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/main/billing"
  min_capacity       = 0
  max_capacity       = 100
}

resource "aws_s3_bucket" "assets" {   # not a level 1 concept yet: ignored
  bucket = "acme-assets"
}
