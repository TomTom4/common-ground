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
    return set(re.findall(rf"{DATABASE}\.(\w+)", json.dumps(r.body)))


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
            # read-only detection arrives with the link convention in step 5
            graph.link(Relation(RelationKind.LINK, f"service:{r.label}", f"database:{name}", {"access": "rw"}))
    return graph
