"""GCP mapping: Cloud Run ↔ Service, Cloud SQL ↔ Database."""

from __future__ import annotations

import json
import re
from pathlib import Path

from common_ground.concepts import ConceptGraph, Kind, Node, Relation, RelationKind, SourceRef
from common_ground.config import Config
from common_ground.stack import detect_framework
from common_ground.terraform import Resource, block, unquote

SERVICE = "google_cloud_run_v2_service"
DATABASE = "google_sql_database_instance"

_INTERNAL_INGRESS = {"INGRESS_TRAFFIC_INTERNAL_ONLY", "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"}
# Cloud Run defaults when the scaling block is absent.
_DEFAULT_MIN, _DEFAULT_MAX = 0, 100


def _service(r: Resource, repo: Path, config: Config) -> Node:
    scaling = block(r.body, "template", "scaling")
    ingress = unquote(r.body.get("ingress", '"INGRESS_TRAFFIC_ALL"'))
    return Node.create(
        Kind.SERVICE,
        r.label,
        {
            "framework": detect_framework(repo / config.paths.services / r.label),
            "exposure": "internal" if ingress in _INTERNAL_INGRESS else "public",
            "min_instances": int(scaling.get("min_instance_count", _DEFAULT_MIN)),
            "max_instances": int(scaling.get("max_instance_count", _DEFAULT_MAX)),
        },
        [SourceRef(r.path, r.address)],
    )


def _size(tier: str) -> str:
    if tier in ("db-f1-micro", "db-g1-small"):
        return "small"
    m = re.match(r"db-custom-(\d+)-", tier)
    if m:
        cpus = int(m.group(1))
        return "small" if cpus <= 1 else "medium" if cpus <= 4 else "large"
    return "custom"


def _database(r: Resource) -> Node:
    version = unquote(r.body.get("database_version", '""'))
    engine = "postgres" if version.startswith("POSTGRES") else "mysql" if version.startswith("MYSQL") else "other"
    tier = unquote(block(r.body, "settings").get("tier", '""'))
    return Node.create(Kind.DATABASE, r.label, {"engine": engine, "size": _size(tier)}, [SourceRef(r.path, r.address)])


def _referenced_databases(r: Resource) -> set[str]:
    return set(re.findall(rf"{DATABASE}\.([\w-]+)", json.dumps(r.body)))


def env_prefix(database: str) -> str:
    return database.upper().replace("-", "_")


def connection_env(database: str) -> str:
    return f"{env_prefix(database)}_DB_CONNECTION"


def access_env(database: str) -> str:
    return f"{env_prefix(database)}_DB_ACCESS"


def _env(r: Resource) -> dict[str, str]:
    out: dict[str, str] = {}
    for containers in block(r.body, "template").get("containers", []):
        for env in containers.get("env", []):
            out[unquote(env.get("name", '""'))] = unquote(env.get("value", '""'))
    return out


def to_graph(resources: list[Resource], repo: Path, config: Config) -> ConceptGraph:
    graph = ConceptGraph()
    services = [r for r in resources if r.type == SERVICE]
    for r in services:
        graph.add(_service(r, repo, config))
    databases = {r.label for r in resources if r.type == DATABASE}
    for r in resources:
        if r.type == DATABASE:
            graph.add(_database(r))
    for r in services:
        for name in sorted(_referenced_databases(r) & databases):
            access = _env(r).get(access_env(name), "rw")
            graph.link(Relation(RelationKind.LINK, f"service:{r.label}", f"database:{name}", {"access": access}))
    return graph


# ---- rendering (concept -> Terraform text) --------------------------------

ENGINE_VERSION = {"postgres": "POSTGRES_16", "mysql": "MYSQL_8_0"}
SIZE_TIER = {"small": "db-custom-1-3840", "medium": "db-custom-2-7680", "large": "db-custom-8-30720"}


def database_file(name: str) -> str:
    return f"{name}_db.tf"


def render_database(name: str, engine: str, size: str, region: str) -> str:
    return f'''\
resource "{DATABASE}" "{name}" {{
  name                = "{name}"
  database_version    = "{ENGINE_VERSION[engine]}"
  region              = "{region}"
  deletion_protection = true

  settings {{
    tier = "{SIZE_TIER[size]}"
  }}
}}
'''


def render_providers(region: str) -> str:
    return f'''\
terraform {{
  required_providers {{
    google = {{
      source  = "hashicorp/google"
      version = "~> 6.0"
    }}
  }}
}}

provider "google" {{
  project = var.project
  region  = "{region}"
}}

variable "project" {{
  type        = string
  description = "GCP project id"
}}
'''


INGRESS = {"public": "INGRESS_TRAFFIC_ALL", "internal": "INGRESS_TRAFFIC_INTERNAL_ONLY"}
# Google's sample image until the service's own image is built and pushed.
PLACEHOLDER_IMAGE = "us-docker.pkg.dev/cloudrun/container/hello"


def service_file(name: str) -> str:
    return f"{name}.tf"


def render_service(name: str, exposure: str, min_instances: int, max_instances: int, region: str) -> str:
    return f'''\
resource "{SERVICE}" "{name}" {{
  name     = "{name}"
  location = "{region}"
  ingress  = "{INGRESS[exposure]}"

  template {{
    scaling {{
      min_instance_count = {min_instances}
      max_instance_count = {max_instances}
    }}

    containers {{
      # TODO: build services/{name} and push it, then use that image.
      image = "{PLACEHOLDER_IMAGE}"
    }}
  }}
}}
'''


def render_env(name: str, value: str) -> str:
    return f"env {{\n  name  = \"{name}\"\n  value = {value}\n}}\n"
