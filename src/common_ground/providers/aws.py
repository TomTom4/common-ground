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
from common_ground.providers import atlas
from common_ground.providers.common import (EnvVar, add_app_relations, app_id, add_bucket_links, add_cache_links, add_queue_links, add_topic_links,
                                            bucket_env, env_prefix, env_refs,
                                            config_keys, secret_env,
                                            secret_label, site_config_local, url_env)
from common_ground.stack import detect_framework, detect_site_framework, detect_ui
from common_ground.terraform import Resource, block, unquote

SERVICE = "aws_ecs_service"
KINDS = frozenset(Kind) - {Kind.GATEWAY, Kind.DOMAIN, Kind.API_GATEWAY}  # no edge yet
TASK = "aws_ecs_task_definition"
SCALING = "aws_appautoscaling_target"
DATABASE = "aws_db_instance"
BUCKET = "aws_s3_bucket"
WEBSITE = "aws_s3_bucket_website_configuration"
OBJECT = "aws_s3_object"
SECRET = "aws_secretsmanager_secret"
CACHE = "aws_elasticache_cluster"
ROLE = "aws_iam_role"
ROLE_POLICY = "aws_iam_role_policy"
TF_PROVIDER = "aws"


def env_local(service: str) -> str:
    return f"{service.replace('-', '_')}_env"


def secrets_local(service: str) -> str:
    return f"{service.replace('-', '_')}_secrets"


def env_prefix(database: str) -> str:
    return database.upper().replace("-", "_")


def database_type(engine: str) -> str:
    return atlas.CLUSTER if engine == "mongodb" else DATABASE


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
    services = [r for r in resources if r.type == SERVICE and not _is_worker(r)]
    workers = [r for r in resources if r.type == SERVICE and _is_worker(r)]
    jobs = [r for r in resources if r.type == TASK and _is_job(r)]
    apps = services + workers + jobs
    databases = {r.label for r in resources if r.type in (DATABASE, atlas.CLUSTER)}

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
                "ui": detect_ui(repo / config.paths.services / r.label),
                "image": _image(by_key.get((TASK, r.label))),
            },
            [SourceRef(r.path, r.address)],
        ))
    for r in workers:
        graph.add(Node.create(Kind.WORKER, r.label,
                              {"instances": int(r.body.get("desired_count", 0)),
                               "image": _image(by_key.get((TASK, r.label)))},
                              [SourceRef(r.path, r.address)]))
    for r in jobs:
        graph.add(Node.create(Kind.JOB, r.label, {"schedule": _schedule_of(resources, r.label), "image": _image(r)},
                              [SourceRef(r.path, r.address)]))

    for r in resources:
        if r.type == DATABASE:
            engine = unquote(r.body.get("engine", '""'))
            engine = engine if engine in ("postgres", "mysql") else "other"
            size = _size(unquote(r.body.get("instance_class", '""')))
            graph.add(Node.create(Kind.DATABASE, r.label, {"engine": engine, "size": size}, [SourceRef(r.path, r.address)]))
    for node in atlas.nodes(resources):
        graph.add(node)

    for r in apps:
        env = locals_.get(env_local(r.label), ({}, ""))[0]
        env = env if isinstance(env, dict) else {}
        parts = [r.body, env]
        if (TASK, r.label) in by_key:
            parts.append(by_key[(TASK, r.label)].body)
        refs = set(re.findall(rf"(?:{DATABASE}|{atlas.CLUSTER})\.([\w-]+)", json.dumps(parts)))
        for name in sorted(refs & databases):
            access = unquote(env.get(access_env(name), '"rw"'))
            graph.link(Relation(RelationKind.LINK, app_id(graph, r.label), f"database:{name}", {"access": access}))

    configs = _add_sites(graph, resources, locals_, repo, config)
    secrets = {r.label: SourceRef(r.path, r.address) for r in resources if r.type == SECRET}
    envs = {r.label: _env_vars(r.label, by_key.get((TASK, r.label)), locals_) for r in apps}
    caches = {r.label: r for r in resources if r.type == CACHE}
    for label, r in caches.items():
        graph.add(Node.create(Kind.CACHE, label,
                              {"engine": "redis", "size": _size(unquote(r.body.get("node_type", '""')))},
                              [SourceRef(r.path, r.address)]))
    add_cache_links(graph, envs, CACHE, set(caches))
    _add_buckets(graph, resources, envs, set(configs) | {n.name for n in graph.nodes_at(1) if n.kind is Kind.STATIC_SITE})
    _add_queues(graph, resources, envs)
    _add_topics(graph, resources, envs)
    add_app_relations(graph, envs, configs, SERVICE, secrets)
    return graph


# A worker is an ECS service Common Ground tags as one: nothing else tells it from a service.
WORKER = SERVICE  # same resource type as a service; the tag tells them apart
WORKER_TAG = '"common-ground" = "worker"'


def _is_worker(r: Resource) -> bool:
    tags = json.dumps(r.body.get("tags", {}))
    return "common-ground" in tags and "worker" in tags


_IMAGE = r'(\bimage\s*=\s*)"([^"]*)"'


def _image(task: Resource | None) -> str:
    m = re.search(_IMAGE, str(task.body.get("container_definitions", ""))) if task else None
    return m.group(2) if m else ""


def _secret_of(value: str) -> str | None:
    m = re.search(rf"{SECRET}\.([\w-]+)", value)
    return m.group(1) if m else None


def _env_vars(service: str, task: Resource | None, locals_: dict[str, tuple[Any, str]]) -> list[EnvVar]:
    out: list[EnvVar] = []
    env = locals_.get(env_local(service), ({}, ""))[0]
    for name, value in (env if isinstance(env, dict) else {}).items():
        out.append(EnvVar(name, str(unquote(value))))
    secrets = locals_.get(secrets_local(service), ({}, ""))[0]
    for name, value in (secrets if isinstance(secrets, dict) else {}).items():
        out.append(EnvVar(name, "", _secret_of(str(value)) or ""))
    if task is not None:  # hand-written inline lists in container_definitions
        text = str(task.body.get("container_definitions", ""))
        for name, value in re.findall(r'\{\s*name\s*=\s*"(\w+)",\s*value\s*=\s*("[^"]*"|[^,}\s]+)\s*\}', text):
            out.append(EnvVar(name, str(unquote(value))))
        for name, value in re.findall(r'\{\s*name\s*=\s*"(\w+)",\s*valueFrom\s*=\s*("[^"]*"|[^,}\s]+)\s*\}', text):
            out.append(EnvVar(name, "", _secret_of(value) or ""))
    return out


def _bucket_of(r: Resource) -> str | None:
    m = re.search(rf"{BUCKET}\.([\w-]+)\.", str(r.body.get("bucket", "")))
    return m.group(1) if m else None


def _add_sites(graph: ConceptGraph, resources: list[Resource], locals_: dict,
               repo: Path, config: Config) -> dict[str, list]:
    buckets = {r.label: r for r in resources if r.type == BUCKET}
    sites = sorted({b for r in resources if r.type == WEBSITE and (b := _bucket_of(r)) in buckets})
    for label in sites:
        r = buckets[label]
        graph.add(Node.create(Kind.STATIC_SITE, label,
                              {"framework": detect_site_framework(repo / config.paths.sites / label)},
                              [SourceRef(r.path, r.address)]))
    configs: dict[str, list] = {}
    for r in resources:
        site = _bucket_of(r) if r.type == OBJECT else None
        if site in sites and unquote(r.body.get("key", '""')) == "config.json":
            configs[site] = config_keys(str(r.body.get("content", "")), SERVICE, locals_)
    return configs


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


def render_service(name: str, exposure: str, min_instances: int, max_instances: int, region: str,
                   image: str = PLACEHOLDER_IMAGE) -> str:
    public = "true" if exposure == "public" else "false"
    todo = (f"  # TODO: build services/{name} and push it, then use that image.\n"
            if image == PLACEHOLDER_IMAGE else "")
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
  task_role_arn            = {ROLE}.{name}_task.arn

{todo}  container_definitions = jsonencode([{{
    name        = "{name}"
    image       = "{image}"
    environment = [for k, v in local.{env_local(name)} : {{ name = k, value = v }}]
    secrets     = [for k, v in local.{secrets_local(name)} : {{ name = k, valueFrom = v }}]
  }}])
}}

# What the app itself may do in AWS (read a bucket, ...): grants attach to this role.
resource "{ROLE}" "{name}_task" {{
  name = "{name}-task"
  assume_role_policy = jsonencode({{
    Version   = "2012-10-17"
    Statement = [{{ Effect = "Allow", Action = "sts:AssumeRole", Principal = {{ Service = "ecs-tasks.amazonaws.com" }} }}]
  }})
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
  {secrets_local(name)} = {{}}
}}
'''


def render_database(name: str, engine: str, size: str | None, region: str) -> str:
    if engine == "mongodb":
        return atlas.render(name, size, "AWS", region)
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

def companion(kind: Kind):
    return None  # no concept here needs an extra Terraform provider


def patch_exposure(doc, name: str, exposure: str, behind_gateway: bool = False, behind_api: bool = False):
    return doc.set_attribute(("resource", SERVICE, name, "network_configuration"), "assign_public_ip",
                             "true" if exposure == "public" else "false")


def patch_scaling(doc, name: str, min_instances: int | None, max_instances: int | None):
    for attr, value in (("min_capacity", min_instances), ("max_capacity", max_instances)):
        if value is not None:
            doc = doc.set_attribute(("resource", SCALING, name), attr, str(int(value)))
    return doc


def patch_image(doc, name: str, image: str):
    return doc.replace_in_attribute(("resource", TASK, name), "container_definitions", _IMAGE, rf'\g<1>"{image}"')


def patch_size(doc, name: str, size: str):
    return doc.set_attribute(("resource", DATABASE, name), "instance_class", f'"{SIZE_CLASS[size]}"')


def patch_link(doc, service: str, database: str, access: str, linked: bool, engine: str = "postgres"):
    local = env_local(service)
    if not linked:
        ref = atlas.connection_ref(database) if engine == "mongodb" else f"{DATABASE}.{database}.endpoint"
        doc = doc.set_object_key(("locals",), local, connection_env(database), ref)
    return doc.set_object_key(("locals",), local, access_env(database), f'"{access}"')


def patch_unlink(doc, service: str, database: str):
    refs = (f"{DATABASE}.{database}.", f"{atlas.CLUSTER}.{database}.")
    return doc.remove_object_keys(("locals",), env_local(service),
                                  lambda k, v: any(r in v for r in refs) or k == access_env(database))


def _remove_locals(doc, names: list[str]):
    for local in names:
        try:
            doc = doc.remove_attribute(("locals",), local)
        except Exception:
            continue
    return doc.remove_empty_blocks(("locals",))


def remove_service(doc, name: str):
    for rtype, label in ((SERVICE, name), (TASK, name), (SCALING, name), (ROLE, f"{name}_task")):
        if doc.has_block(("resource", rtype, label)):
            doc = doc.remove_block(("resource", rtype, label))
    return _remove_locals(doc, [env_local(name), secrets_local(name)])


def remove_database(doc, name: str, engine: str = "postgres"):
    return doc.remove_block(("resource", database_type(engine), name))


# ---- static sites, calls, third parties -------------------------------------

PUBLIC_ACCESS = "aws_s3_bucket_public_access_block"
POLICY = "aws_s3_bucket_policy"
SITE_TYPES = (BUCKET, WEBSITE, PUBLIC_ACCESS, POLICY)


def site_file(name: str) -> str:
    return f"{name}_site.tf"


def service_url(service: str) -> str:
    # ECS has no URL of its own: services reach each other by name inside the VPC.
    return f'"http://${{{SERVICE}.{service}.name}}.internal:8080"'


def render_site(name: str, region: str) -> str:
    local = site_config_local(name)
    return f'''\
# Static site: built files go in this bucket; the app reads config.json at startup.
resource "{BUCKET}" "{name}" {{
  bucket_prefix = "{name}-"
}}

resource "{WEBSITE}" "{name}" {{
  bucket = {BUCKET}.{name}.id

  index_document {{
    suffix = "index.html"
  }}
}}

resource "{PUBLIC_ACCESS}" "{name}" {{
  bucket                  = {BUCKET}.{name}.id
  block_public_acls       = false
  block_public_policy     = false
  ignore_public_acls      = false
  restrict_public_buckets = false
}}

resource "{POLICY}" "{name}" {{
  bucket     = {BUCKET}.{name}.id
  depends_on = [{PUBLIC_ACCESS}.{name}]
  policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect    = "Allow"
      Principal = "*"
      Action    = "s3:GetObject"
      Resource  = "${{{BUCKET}.{name}.arn}}/*"
    }}]
  }})
}}

resource "{OBJECT}" "{local}" {{
  bucket  = {BUCKET}.{name}.id
  key     = "config.json"
  content = jsonencode(local.{local})
}}

locals {{
  {local} = {{}}
}}
'''


def render_secret(third_party: str) -> str:
    return f'''\
resource "{SECRET}" "{secret_label(third_party)}" {{
  name = "{third_party}-api-key"
}}
'''


def patch_call(doc, source_kind: str, source: str, target: str):
    local = site_config_local(source) if source_kind == "static_site" else env_local(source)
    return doc.set_object_key(("locals",), local, url_env(target), service_url(target))


def patch_uncall(doc, source_kind: str, source: str, target: str):
    local = site_config_local(source) if source_kind == "static_site" else env_local(source)
    ref = f"{SERVICE}.{target}."
    return doc.remove_object_keys(("locals",), local, lambda k, v: ref in v)


def patch_use(doc, service: str, third_party: str):
    return doc.set_object_key(("locals",), secrets_local(service), secret_env(third_party),
                              f"{SECRET}.{secret_label(third_party)}.arn")


def patch_drop(doc, service: str, env_names: list[str]):
    found = False
    for local in (env_local(service), secrets_local(service)):
        try:
            doc = doc.remove_object_keys(("locals",), local, lambda k, v: k in env_names)
            found = True
        except Exception:
            continue
    if not found:
        from common_ground.hcl_patch import PatchError
        raise PatchError(f"neither local.{env_local(service)} nor local.{secrets_local(service)} found")
    return doc


def remove_secret(doc, label: str):
    return doc.remove_block(("resource", SECRET, label))


def remove_site(doc, name: str):
    for rtype, label in [(t, name) for t in SITE_TYPES] + [(OBJECT, site_config_local(name))]:
        if doc.has_block(("resource", rtype, label)):
            doc = doc.remove_block(("resource", rtype, label))
    return _remove_locals(doc, [site_config_local(name)])


# ---- caches -------------------------------------------------------------------

CACHE_NODE = {"small": "cache.t4g.small", "medium": "cache.m7g.large", "large": "cache.m7g.2xlarge"}


def cache_file(name: str) -> str:
    return f"{name}_cache.tf"


def render_cache(name: str, size: str, region: str) -> str:
    return f'''\
# Redis cache (ElastiCache), reachable inside the VPC.
resource "{CACHE}" "{name}" {{
  cluster_id      = "{name}"
  engine          = "redis"
  node_type       = "{CACHE_NODE[size]}"
  num_cache_nodes = 1
}}
'''


def patch_cache_size(doc, name: str, size: str):
    return doc.set_attribute(("resource", CACHE, name), "node_type", f'"{CACHE_NODE[size]}"')


def patch_link_cache(doc, service: str, cache: str):
    url = f'"redis://${{{CACHE}.{cache}.cache_nodes[0].address}}:6379"'
    return doc.set_object_key(("locals",), env_local(service), url_env(cache), url)


def patch_unlink_cache(doc, service: str, cache: str):
    ref = f"{CACHE}.{cache}."
    return doc.remove_object_keys(("locals",), env_local(service), lambda k, v: ref in v)


def remove_cache(doc, name: str):
    return doc.remove_block(("resource", CACHE, name))


# ---- buckets ------------------------------------------------------------------

READ_ACTIONS = ["s3:GetObject", "s3:ListBucket"]
BUCKET_ACTIONS = {"ro": READ_ACTIONS, "rw": READ_ACTIONS + ["s3:PutObject", "s3:DeleteObject"]}


def _add_buckets(graph: ConceptGraph, resources: list[Resource], envs: dict[str, list[EnvVar]], sites: set[str]) -> None:
    buckets = {r.label: r for r in resources if r.type == BUCKET and r.label not in sites}
    for label, r in buckets.items():
        graph.add(Node.create(Kind.BUCKET, label, {}, [SourceRef(r.path, r.address)]))

    def access(service: str, bucket: str) -> str:
        found = grants(resources, service, bucket)
        return "ro" if found and all("s3:PutObject" not in json.dumps(g.body) for g in found) else "rw"

    add_bucket_links(graph, envs, BUCKET, set(buckets), access)


def bucket_file(name: str) -> str:
    return f"{name}_bucket.tf"


def render_bucket(name: str, region: str) -> str:
    return f'''\
# Private bucket (files, uploads): apps get its name as {bucket_env(name)} and an IAM grant.
resource "{BUCKET}" "{name}" {{
  bucket_prefix = "{name}-"
}}

resource "{PUBLIC_ACCESS}" "{name}" {{
  bucket                  = {BUCKET}.{name}.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}}
'''


def _task_role(resources: list[Resource], service: str) -> str | None:
    task = next((r for r in resources if (r.type, r.label) == (TASK, service)), None)
    m = re.search(rf"{ROLE}\.([\w-]+)\.arn", str(task.body.get("task_role_arn", ""))) if task else None
    return m.group(1) if m else None


def grants(resources: list[Resource], service: str, bucket: str) -> list[Resource]:
    """The role policies giving this app's task role access to this bucket."""
    return _role_policies(resources, service, f"{BUCKET}.{bucket}.")


def render_grant(resources: list[Resource], service: str, bucket: str, access: str) -> str | None:
    role = _task_role(resources, service)
    if role is None:
        return None  # no task role to attach the grant to
    actions = ", ".join(f'"{a}"' for a in BUCKET_ACTIONS[access])
    return f'''\
resource "{ROLE_POLICY}" "{service}_{bucket}" {{
  name = "{service}-{bucket}"
  role = {ROLE}.{role}.id
  policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect   = "Allow"
      Action   = [{actions}]
      Resource = [{BUCKET}.{bucket}.arn, "${{{BUCKET}.{bucket}.arn}}/*"]
    }}]
  }})
}}
'''


def patch_link_bucket(doc, service: str, bucket: str):
    return doc.set_object_key(("locals",), env_local(service), bucket_env(bucket), f"{BUCKET}.{bucket}.bucket")


def patch_unlink_bucket(doc, service: str, bucket: str):
    ref = f"{BUCKET}.{bucket}."
    return doc.remove_object_keys(("locals",), env_local(service), lambda k, v: ref in v)


def remove_bucket(doc, name: str):
    for rtype in (BUCKET, PUBLIC_ACCESS):
        if doc.has_block(("resource", rtype, name)):
            doc = doc.remove_block(("resource", rtype, name))
    return doc


# ---- queues: SQS -----------------------------------------------------------------------

QUEUE = "aws_sqs_queue"
SEND_ACTIONS = ["sqs:SendMessage"]
RECEIVE_ACTIONS = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility"]


def queue_file(name: str) -> str:
    return f"{name}_queue.tf"


def queue_env(queue: str, mode: str) -> str:
    return f"{env_prefix(queue)}_QUEUE_URL"


def _role_policies(resources: list[Resource], service: str, ref: str) -> list[Resource]:
    """Policies on the app's task role that mention `ref` (e.g. "aws_sqs_queue.jobs.")."""
    role = _task_role(resources, service)
    if role is None:
        return []
    return [r for r in resources if r.type == ROLE_POLICY
            and f"{ROLE}.{role}." in str(r.body.get("role", ""))
            and ref in json.dumps(r.body.get("policy", ""))]


def _add_queues(graph: ConceptGraph, resources: list[Resource], envs: dict[str, list[EnvVar]]) -> None:
    own = _subscriber_queues(resources)  # a topic subscriber's own queue is part of the topic, not a Queue
    queues = {r.label: r for r in resources if r.type == QUEUE and r.label not in own}
    for label, r in queues.items():
        graph.add(Node.create(Kind.QUEUE, label, {}, [SourceRef(r.path, r.address)]))
    links = {}
    for service, vars_ in envs.items():
        found = {}
        for queue, names in env_refs(vars_, QUEUE, set(queues)).items():
            grants = queue_grants(resources, service, queue)
            receives = any("sqs:ReceiveMessage" in json.dumps(g.body) for g in grants)
            found[queue] = ("receive" if receives else "send", names)
        links[service] = found
    add_queue_links(graph, links)


def render_queue(name: str, region: str) -> str:
    return f'''\
# Queue (SQS): each message goes to one receiver.
resource "{QUEUE}" "{name}" {{
  name = "{name}"
}}
'''


def queue_grants(resources: list[Resource], service: str, queue: str) -> list[Resource]:
    return _role_policies(resources, service, f"{QUEUE}.{queue}.")


def render_queue_grant(resources: list[Resource], service: str, queue: str, mode: str) -> str | None:
    role = _task_role(resources, service)
    if role is None:
        return None
    actions = ", ".join(f'"{a}"' for a in (SEND_ACTIONS if mode == "send" else RECEIVE_ACTIONS))
    return f'''\
resource "{ROLE_POLICY}" "{service}_{queue}" {{
  name = "{service}-{queue}"
  role = {ROLE}.{role}.id
  policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect   = "Allow"
      Action   = [{actions}]
      Resource = {QUEUE}.{queue}.arn
    }}]
  }})
}}
'''


def patch_link_queue(doc, service: str, queue: str, mode: str):
    return doc.set_object_key(("locals",), env_local(service), queue_env(queue, mode), f"{QUEUE}.{queue}.url")


def patch_unlink_queue(doc, service: str, queue: str):
    ref = f"{QUEUE}.{queue}."
    return doc.remove_object_keys(("locals",), env_local(service), lambda k, v: ref in v)


def remove_queue(doc, name: str):
    return doc.remove_block(("resource", QUEUE, name))


# ---- topics (fan-out): SNS, and one SQS queue per subscriber -------------------------

TOPIC = "aws_sns_topic"
TOPIC_SUBSCRIPTION = "aws_sns_topic_subscription"
QUEUE_POLICY = "aws_sqs_queue_policy"


def topic_file(name: str) -> str:
    return f"{name}_topic.tf"


def topic_env(topic: str, mode: str) -> str:
    return f"{env_prefix(topic)}_{'TOPIC_ARN' if mode == 'publish' else 'QUEUE_URL'}"


def _subscriber_queues(resources: list[Resource]) -> dict[str, str]:
    """SQS queue label -> the SNS topic label it is subscribed to."""
    out = {}
    for r in resources:
        if r.type == TOPIC_SUBSCRIPTION:
            q = re.search(rf"{QUEUE}\.([\w-]+)\.", str(r.body.get("endpoint", "")))
            t = re.search(rf"{TOPIC}\.([\w-]+)\.", str(r.body.get("topic_arn", "")))
            if q and t:
                out[q.group(1)] = t.group(1)
    return out


def _add_topics(graph: ConceptGraph, resources: list[Resource], envs: dict[str, list[EnvVar]]) -> None:
    topics = {r.label: r for r in resources if r.type == TOPIC}
    for label, r in topics.items():
        graph.add(Node.create(Kind.TOPIC, label, {}, [SourceRef(r.path, r.address)]))
    own = {q: t for q, t in _subscriber_queues(resources).items() if t in topics}
    links = {}
    for app, vars_ in envs.items():
        links[app] = [(topic, "publish", names) for topic, names in env_refs(vars_, TOPIC, set(topics)).items()]
        links[app] += [(own[queue], "subscribe", names) for queue, names in env_refs(vars_, QUEUE, set(own)).items()]
    add_topic_links(graph, links)


def render_topic(name: str, region: str) -> str:
    return f'''\
# Topic (SNS): every subscriber gets its own copy of each message, in its own SQS queue.
resource "{TOPIC}" "{name}" {{
  name = "{name}"
}}
'''


def _own_queue(topic: str, app: str) -> str:
    return f"{topic}_{app}"


def topic_grants(resources: list[Resource], app: str, topic: str, mode: str | None = None) -> list[Resource]:
    """The app's policies on the topic, and its own queue with what subscribes it (they go with the link); of one mode, or both."""
    queues = [q for q, t in _subscriber_queues(resources).items() if t == topic] if mode != "publish" else []
    policies = _role_policies(resources, app, f"{TOPIC}.{topic}.") if mode != "subscribe" else []
    mine = []
    for q in queues:
        found = _role_policies(resources, app, f"{QUEUE}.{q}.")
        if found:
            policies += [p for p in found if p not in policies]
            mine.append(q)
    parts = [r for r in resources for q in mine
             if (r.type == QUEUE and r.label == q)
             or (r.type == TOPIC_SUBSCRIPTION and f"{QUEUE}.{q}." in str(r.body.get("endpoint", "")))
             or (r.type == QUEUE_POLICY and f"{QUEUE}.{q}." in str(r.body.get("queue_url", "")))]
    return policies + parts


def render_topic_link(resources: list[Resource], app: str, topic: str, mode: str) -> str | None:
    role = _task_role(resources, app)
    if role is None:
        return None
    if mode == "publish":
        return f'''\
resource "{ROLE_POLICY}" "{app}_{topic}" {{
  name = "{app}-{topic}"
  role = {ROLE}.{role}.id
  policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect   = "Allow"
      Action   = ["sns:Publish"]
      Resource = {TOPIC}.{topic}.arn
    }}]
  }})
}}
'''
    q = _own_queue(topic, app)
    actions = ", ".join(f'"{a}"' for a in RECEIVE_ACTIONS)
    return f'''\
# {app}'s own queue: it gets a copy of every message published to {topic}.
resource "{QUEUE}" "{q}" {{
  name = "{topic}-{app}"
}}

resource "{TOPIC_SUBSCRIPTION}" "{q}" {{
  topic_arn            = {TOPIC}.{topic}.arn
  protocol             = "sqs"
  endpoint             = {QUEUE}.{q}.arn
  raw_message_delivery = true
}}

resource "{QUEUE_POLICY}" "{q}" {{
  queue_url = {QUEUE}.{q}.id
  policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect    = "Allow"
      Principal = {{ Service = "sns.amazonaws.com" }}
      Action    = "sqs:SendMessage"
      Resource  = {QUEUE}.{q}.arn
      Condition = {{ ArnEquals = {{ "aws:SourceArn" = {TOPIC}.{topic}.arn }} }}
    }}]
  }})
}}

resource "{ROLE_POLICY}" "{app}_{topic}_receive" {{
  name = "{app}-{topic}-receive"
  role = {ROLE}.{role}.id
  policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [{{
      Effect   = "Allow"
      Action   = [{actions}]
      Resource = {QUEUE}.{q}.arn
    }}]
  }})
}}
'''


def patch_link_topic(doc, app: str, topic: str, mode: str):
    ref = f"{TOPIC}.{topic}.arn" if mode == "publish" else f"{QUEUE}.{_own_queue(topic, app)}.url"
    return doc.set_object_key(("locals",), env_local(app), topic_env(topic, mode), ref)


def patch_unlink_topic(doc, resources: list[Resource], app: str, topic: str, mode: str | None = None):
    queues = [q for q, t in _subscriber_queues(resources).items() if t == topic]
    refs = ([f"{TOPIC}.{topic}."] if mode != "subscribe" else []) + ([f"{QUEUE}.{q}." for q in queues] if mode != "publish" else [])
    return doc.remove_object_keys(("locals",), env_local(app), lambda k, v: any(r in v for r in refs))


def remove_topic(doc, name: str):
    return doc.remove_block(("resource", TOPIC, name))


# ---- workers: an ECS service with no public IP, tagged as a worker ------------------

def render_worker(name: str, instances: int, region: str, image: str = PLACEHOLDER_IMAGE) -> str:
    service = render_service(name, "internal", instances, instances, region, image)
    # a fixed number of tasks, no autoscaling target
    start = service.index(f'resource "{SCALING}"')
    end = service.index("}\n", start) + 2
    service = service[:start] + service[end:].lstrip("\n")
    return service.replace(
        f'  launch_type     = "FARGATE"\n',
        f'  launch_type     = "FARGATE"\n  desired_count   = {instances}\n  tags            = {{ {WORKER_TAG} }}\n', 1,
    ).replace(f'resource "{SERVICE}" "{name}" {{', f'# Worker: runs all the time, has no URL.\nresource "{SERVICE}" "{name}" {{', 1)


def patch_instances(doc, name: str, instances: int):
    return doc.set_attribute(("resource", SERVICE, name), "desired_count", str(int(instances)))


# ---- jobs: an ECS task definition tagged as a job, run by EventBridge Scheduler -----------

JOB = TASK
JOB_TAG = '"common-ground" = "job"'
SCHEDULE = "aws_scheduler_schedule"


def _is_job(r: Resource) -> bool:
    tags = json.dumps(r.body.get("tags", {}))
    return "common-ground" in tags and "job" in tags


def to_aws_cron(schedule: str) -> str:
    """Unix cron (5 fields, weekday 0-6 from Sunday) -> EventBridge cron (6 fields, weekday 1-7, one of day/weekday is ?)."""
    minute, hour, dom, month, dow = schedule.split()
    if dow == "*":
        dow = "?"
    else:
        dom = "?"
        dow = re.sub(r"\d+", lambda m: str(int(m.group()) + 1), dow)
    return f"cron({minute} {hour} {dom} {month} {dow} *)"


def from_aws_cron(expression: str) -> str:
    m = re.match(r"^cron\((.*)\)$", expression)
    if not m:
        return expression  # rate(...) or at(...): shown as written
    minute, hour, dom, month, dow = m.group(1).split()[:5]
    if dow != "?":
        dow = re.sub(r"\d+", lambda d: str(int(d.group()) - 1), dow)
    return " ".join("*" if f == "?" else f for f in (minute, hour, dom, month, dow))


def _schedule_of(resources: list[Resource], name: str) -> str:
    return next((from_aws_cron(unquote(r.body.get("schedule_expression", '""'))) for r in resources
                 if r.type == SCHEDULE and f"{TASK}.{name}." in json.dumps(r.body)), "")


def render_schedule(name: str, schedule: str, region: str) -> str:
    return f'''\
# Runs the {name} job on a schedule (cron, UTC).
resource "{SCHEDULE}" "{name}" {{
  name                = "{name}"
  schedule_expression = "{to_aws_cron(schedule)}"

  flexible_time_window {{
    mode = "OFF"
  }}

  target {{
    arn      = aws_ecs_cluster.main.arn
    role_arn = {ROLE}.{name}_scheduler.arn

    ecs_parameters {{
      task_definition_arn = {TASK}.{name}.arn
      launch_type         = "FARGATE"

      network_configuration {{
        subnets          = var.subnets
        assign_public_ip = false
      }}
    }}
  }}
}}

# What the scheduler may do: start this task, handing it its role.
resource "{ROLE}" "{name}_scheduler" {{
  name = "{name}-scheduler"
  assume_role_policy = jsonencode({{
    Version   = "2012-10-17"
    Statement = [{{ Effect = "Allow", Action = "sts:AssumeRole", Principal = {{ Service = "scheduler.amazonaws.com" }} }}]
  }})
}}

resource "{ROLE_POLICY}" "{name}_scheduler" {{
  name = "{name}-scheduler"
  role = {ROLE}.{name}_scheduler.id
  policy = jsonencode({{
    Version = "2012-10-17"
    Statement = [
      {{ Effect = "Allow", Action = "ecs:RunTask", Resource = {TASK}.{name}.arn }},
      {{ Effect = "Allow", Action = "iam:PassRole", Resource = {ROLE}.{name}_task.arn }},
    ]
  }})
}}
'''


def render_job(name: str, schedule: str, region: str, image: str = PLACEHOLDER_IMAGE) -> str:
    service = render_service(name, "internal", 0, 1, region, image)
    task = service[service.index(f'resource "{TASK}"'):service.index(f'resource "{SCALING}"')]
    task = task.replace(
        f'  task_role_arn            = {ROLE}.{name}_task.arn\n',
        f'  task_role_arn            = {ROLE}.{name}_task.arn\n  tags                     = {{ {JOB_TAG} }}\n', 1)
    locals_ = service[service.index("locals {"):]
    job = f"# Job: runs to completion, then stops. Start it by hand, or on a schedule.\n{task}{locals_}"
    return job + ("\n" + render_schedule(name, schedule, region) if schedule else "")


def _schedule_blocks(name: str) -> list[tuple[str, ...]]:
    return [("resource", SCHEDULE, name), ("resource", ROLE, f"{name}_scheduler"),
            ("resource", ROLE_POLICY, f"{name}_scheduler")]


def patch_schedule(doc, name: str, schedule: str, region: str):
    scheduled = doc.has_block(("resource", SCHEDULE, name))
    if scheduled and schedule:
        return doc.set_attribute(("resource", SCHEDULE, name), "schedule_expression", f'"{to_aws_cron(schedule)}"')
    if scheduled:
        for path in _schedule_blocks(name):
            if doc.has_block(path):
                doc = doc.remove_block(path)
        return doc
    return doc.append_block(render_schedule(name, schedule, region)) if schedule else doc


def remove_job(doc, name: str):
    doc = patch_schedule(doc, name, "", "")
    for rtype, label in ((TASK, name), (ROLE, f"{name}_task")):
        if doc.has_block(("resource", rtype, label)):
            doc = doc.remove_block(("resource", rtype, label))
    return _remove_locals(doc, [env_local(name), secrets_local(name)])
