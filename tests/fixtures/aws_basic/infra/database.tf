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

resource "mongodbatlas_advanced_cluster" "events" {
  project_id   = var.atlas_project_id
  name         = "events"
  cluster_type = "REPLICASET"

  replication_specs {
    region_configs {
      provider_name = "AWS"
      region_name   = "EU_WEST_1"
      priority      = 7

      electable_specs {
        instance_size = "M30"
        node_count    = 3
      }
    }
  }
}
