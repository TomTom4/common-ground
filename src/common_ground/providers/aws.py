"""AWS mapping: ECS Fargate ↔ Service, RDS ↔ Database.

A service is a group of resources sharing its label: aws_ecs_service,
aws_ecs_task_definition, aws_appautoscaling_target, and the local
`<label>_env` holding its environment variables.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from common_ground.concepts import ConceptGraph, Kind, Node, Relation, RelationKind, SourceRef
from common_ground.config import Config
from common_ground.stack import detect_framework
from common_ground.terraform import Resource, block, unquote

SERVICE = "aws_ecs_service"
TASK = "aws_ecs_task_definition"
SCALING = "aws_appautoscaling_target"
DATABASE = "aws_db_instance"
TF_PROVIDER = "aws"


def env_local(service: str) -> str:
    return f"{service.replace('-', '_')}_env"


def env_prefix(database: str) -> str:
    return database.upper().replace("-", "_")


def connection_env(database: str) -> str:
    return f"{env_prefix(database)}_DB_CONNECTION"


def access_env(database: str) -> str:
    return f"{env_prefix(database)}_DB_ACCESS"


def _truthy(value: Any) -> bool:
    return value is True or unquote(value) == "true"


def _size(instance_class: str) -> str:
    word = instance_class.rsplit(".", 1)[-1]
    if word in ("micro", "small"):
        return "small"
    if word in ("medium", "large"):
        return "medium"
    return "large"


def to_graph(resources: list[Resource], locals_: dict[str, tuple[Any, str]], repo: Path, config: Config) -> ConceptGraph:
    graph = ConceptGraph()
    by_key = {(r.type, r.label): r for r in resources}
    services = [r for r in resources if r.type == SERVICE]
    databases = {r.label for r in resources if r.type == DATABASE}

    for r in services:
        net = block(r.body, "network_configuration")
        scaling = by_key.get((SCALING, r.label))
        desired = int(r.body.get("desired_count", 0))  # Terraform default
        graph.add(Node.create(
            Kind.SERVICE,
            r.label,
            {
                "framework": detect_framework(repo / config.paths.services / r.label),
                "exposure": "public" if _truthy(net.get("assign_public_ip", False)) else "internal",
                "min_instances": int(scaling.body.get("min_capacity", desired)) if scaling else desired,
                "max_instances": int(scaling.body.get("max_capacity", desired)) if scaling else desired,
            },
            [SourceRef(r.path, r.address)],
        ))

    for r in resources:
        if r.type == DATABASE:
            engine = unquote(r.body.get("engine", '""'))
            engine = engine if engine in ("postgres", "mysql") else "other"
            size = _size(unquote(r.body.get("instance_class", '""')))
            graph.add(Node.create(Kind.DATABASE, r.label, {"engine": engine, "size": size}, [SourceRef(r.path, r.address)]))

    for r in services:
        env = locals_.get(env_local(r.label), ({}, ""))[0]
        env = env if isinstance(env, dict) else {}
        parts = [r.body, env]
        if (TASK, r.label) in by_key:
            parts.append(by_key[(TASK, r.label)].body)
        refs = set(re.findall(rf"{DATABASE}\.([\w-]+)", json.dumps(parts)))
        for name in sorted(refs & databases):
            access = unquote(env.get(access_env(name), '"rw"'))
            graph.link(Relation(RelationKind.LINK, f"service:{r.label}", f"database:{name}", {"access": access}))
    return graph


# ---- rendering (concept -> Terraform text) --------------------------------

ENGINE_VERSION = {"postgres": "16", "mysql": "8.0"}
SIZE_CLASS = {"small": "db.t4g.small", "medium": "db.m7g.large", "large": "db.m7g.2xlarge"}
PLACEHOLDER_IMAGE = "public.ecr.aws/docker/library/nginx:latest"


def service_file(name: str) -> str:
    return f"{name}.tf"


def database_file(name: str) -> str:
    return f"{name}_db.tf"


def render_providers(region: str) -> str:
    return f'''\
terraform {{
  required_providers {{
    aws = {{
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }}
  }}
}}

provider "aws" {{
  region = "{region}"
}}

resource "aws_ecs_cluster" "main" {{
  name = "main"
}}

variable "subnets" {{
  type        = list(string)
  description = "Subnets for ECS services"
}}
'''


def render_service(name: str, exposure: str, min_instances: int, max_instances: int, region: str) -> str:
    public = "true" if exposure == "public" else "false"
    return f'''\
resource "{SERVICE}" "{name}" {{
  name            = "{name}"
  cluster         = aws_ecs_cluster.main.id
  task_definition = {TASK}.{name}.arn
  launch_type     = "FARGATE"

  network_configuration {{
    subnets          = var.subnets
    assign_public_ip = {public}
  }}
}}

resource "{TASK}" "{name}" {{
  family                   = "{name}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512

  # TODO: build services/{name} and push it, then use that image.
  container_definitions = jsonencode([{{
    name        = "{name}"
    image       = "{PLACEHOLDER_IMAGE}"
    environment = [for k, v in local.{env_local(name)} : {{ name = k, value = v }}]
  }}])
}}

resource "{SCALING}" "{name}" {{
  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${{aws_ecs_cluster.main.name}}/${{{SERVICE}.{name}.name}}"
  min_capacity       = {min_instances}
  max_capacity       = {max_instances}
}}

locals {{
  {env_local(name)} = {{
    SERVICE_NAME = "{name}"
  }}
}}
'''


def render_database(name: str, engine: str, size: str, region: str) -> str:
    return f'''\
resource "{DATABASE}" "{name}" {{
  identifier                  = "{name}"
  engine                      = "{engine}"
  engine_version              = "{ENGINE_VERSION[engine]}"
  instance_class              = "{SIZE_CLASS[size]}"
  allocated_storage           = 20
  username                    = "app"
  manage_master_user_password = true
  deletion_protection         = true
  skip_final_snapshot         = false
}}
'''


# ---- patching (edits on existing code) ------------------------------------

def patch_exposure(doc, name: str, exposure: str):
    return doc.set_attribute(("resource", SERVICE, name, "network_configuration"), "assign_public_ip",
                             "true" if exposure == "public" else "false")


def patch_scaling(doc, name: str, min_instances: int | None, max_instances: int | None):
    for attr, value in (("min_capacity", min_instances), ("max_capacity", max_instances)):
        if value is not None:
            doc = doc.set_attribute(("resource", SCALING, name), attr, str(int(value)))
    return doc


def patch_size(doc, name: str, size: str):
    return doc.set_attribute(("resource", DATABASE, name), "instance_class", f'"{SIZE_CLASS[size]}"')


def patch_link(doc, service: str, database: str, access: str, linked: bool):
    local = env_local(service)
    if not linked:
        doc = doc.set_object_key(("locals",), local, connection_env(database), f"{DATABASE}.{database}.endpoint")
    return doc.set_object_key(("locals",), local, access_env(database), f'"{access}"')


def patch_unlink(doc, service: str, database: str):
    ref = f"{DATABASE}.{database}."
    return doc.remove_object_keys(("locals",), env_local(service),
                                  lambda k, v: ref in v or k == access_env(database))


def remove_service(doc, name: str):
    for rtype in (SERVICE, TASK, SCALING):
        if doc.has_block(("resource", rtype, name)):
            doc = doc.remove_block(("resource", rtype, name))
    try:
        doc = doc.remove_attribute(("locals",), env_local(name))
    except Exception:
        return doc
    return doc.remove_empty_blocks(("locals",))


def remove_database(doc, name: str):
    return doc.remove_block(("resource", DATABASE, name))
