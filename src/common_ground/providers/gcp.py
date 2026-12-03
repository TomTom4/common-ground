"""GCP mapping: Cloud Run ↔ Service, Cloud SQL / MongoDB Atlas ↔ Database."""

from __future__ import annotations

import json
import re
from pathlib import Path

from common_ground.concepts import ConceptGraph, Kind, Node, Relation, RelationKind, SourceRef
from common_ground.config import Config
from common_ground.providers import atlas
from common_ground.providers.common import (EnvVar, add_app_relations, app_id, add_bucket_links, add_cache_links, add_queue_links,
                                            bucket_env, env_prefix, env_refs,
                                            config_keys, secret_env,
                                            secret_label, site_config_local, url_env)
from common_ground.stack import detect_framework, detect_site_framework, detect_ui
from common_ground.terraform import Resource, block, unquote

SERVICE = "google_cloud_run_v2_service"
WORKER = "google_cloud_run_v2_worker_pool"
APP_TYPES = (SERVICE, WORKER)
DATABASE = "google_sql_database_instance"
BUCKET = "google_storage_bucket"
OBJECT = "google_storage_bucket_object"
SECRET = "google_secret_manager_secret"
CACHE = "google_redis_instance"
TF_PROVIDER = "google"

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
            "ui": detect_ui(repo / config.paths.services / r.label),
            "image": unquote(block(r.body, "template", "containers").get("image", '""')),
        },
        [SourceRef(r.path, r.address)],
    )


def _worker(r: Resource) -> Node:
    return Node.create(
        Kind.WORKER, r.label,
        {"instances": int(block(r.body, "scaling").get("manual_instance_count", 1)),
         "image": unquote(block(r.body, "template", "containers").get("image", '""'))},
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
    return set(re.findall(rf"(?:{DATABASE}|{atlas.CLUSTER})\.([\w-]+)", json.dumps(r.body)))


def database_type(engine: str) -> str:
    return atlas.CLUSTER if engine == "mongodb" else DATABASE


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


def _env_vars(r: Resource) -> list[EnvVar]:
    out: list[EnvVar] = []
    for containers in block(r.body, "template").get("containers", []):
        for env in containers.get("env", []):
            name = unquote(env.get("name", '""'))
            if "value_source" in env:
                secret = re.findall(rf"{SECRET}\.([\w-]+)", json.dumps(env["value_source"]))
                out.append(EnvVar(name, "", secret[0] if secret else ""))
            else:
                out.append(EnvVar(name, str(unquote(env.get("value", '""')))))
    return out


def _bucket_of(r: Resource) -> str | None:
    m = re.search(rf"{BUCKET}\.([\w-]+)\.", str(r.body.get("bucket", "")))
    return m.group(1) if m else None


def _add_sites(graph: ConceptGraph, resources: list[Resource], locals_: dict,
               repo: Path, config: Config) -> dict[str, list]:
    sites = {r.label: r for r in resources if r.type == BUCKET and "website" in r.body}
    for label, r in sites.items():
        graph.add(Node.create(Kind.STATIC_SITE, label,
                              {"framework": detect_site_framework(repo / config.paths.sites / label)},
                              [SourceRef(r.path, r.address)]))
    configs: dict[str, list] = {}
    for r in resources:
        site = _bucket_of(r) if r.type == OBJECT else None
        if site in sites and unquote(r.body.get("name", '""')) == "config.json":
            configs[site] = config_keys(str(r.body.get("content", "")), SERVICE, locals_)
    return configs


def to_graph(resources: list[Resource], locals_: dict, repo: Path, config: Config) -> ConceptGraph:
    graph = ConceptGraph()
    services = [r for r in resources if r.type == SERVICE]
    for r in services:
        graph.add(_service(r, repo, config))
    workers = [r for r in resources if r.type == WORKER]
    for r in workers:
        graph.add(_worker(r))
    apps = services + workers
    databases = {r.label for r in resources if r.type in (DATABASE, atlas.CLUSTER)}
    for r in resources:
        if r.type == DATABASE:
            graph.add(_database(r))
    for node in atlas.nodes(resources):
        graph.add(node)
    for r in apps:
        for name in sorted(_referenced_databases(r) & databases):
            access = _env(r).get(access_env(name), "rw")
            graph.link(Relation(RelationKind.LINK, app_id(graph, r.label), f"database:{name}", {"access": access}))
    envs = {r.label: _env_vars(r) for r in apps}
    _add_caches(graph, resources, envs)
    _add_buckets(graph, resources, envs)
    _add_queues(graph, resources, envs)
    configs = _add_sites(graph, resources, locals_, repo, config)
    secrets = {r.label: SourceRef(r.path, r.address) for r in resources if r.type == SECRET}
    add_app_relations(graph, envs, configs, SERVICE, secrets)
    return graph


def _cache_size(gb: float) -> str:
    return "small" if gb <= 1 else "medium" if gb <= 5 else "large"


def _add_caches(graph: ConceptGraph, resources: list[Resource], envs: dict[str, list[EnvVar]]) -> None:
    caches = {r.label: r for r in resources if r.type == CACHE}
    for label, r in caches.items():
        graph.add(Node.create(Kind.CACHE, label,
                              {"engine": "redis", "size": _cache_size(float(r.body.get("memory_size_gb", 1)))},
                              [SourceRef(r.path, r.address)]))
    add_cache_links(graph, envs, CACHE, set(caches))


def _add_buckets(graph: ConceptGraph, resources: list[Resource], envs: dict[str, list[EnvVar]]) -> None:
    buckets = {r.label: r for r in resources if r.type == BUCKET and "website" not in r.body}
    for label, r in buckets.items():
        graph.add(Node.create(Kind.BUCKET, label, {}, [SourceRef(r.path, r.address)]))

    def access(service: str, bucket: str) -> str:
        roles = {unquote(g.body.get("role", '""')) for g in grants(resources, service, bucket)}
        return "ro" if roles and roles <= {READ_ROLE} else "rw"

    add_bucket_links(graph, envs, BUCKET, set(buckets), access)


# ---- rendering (concept -> Terraform text) --------------------------------

ENGINE_VERSION = {"postgres": "POSTGRES_16", "mysql": "MYSQL_8_0"}
SIZE_TIER = {"small": "db-custom-1-3840", "medium": "db-custom-2-7680", "large": "db-custom-8-30720"}


def database_file(name: str) -> str:
    return f"{name}_db.tf"


def render_database(name: str, engine: str, size: str | None, region: str) -> str:
    if engine == "mongodb":
        return atlas.render(name, size, "GCP", region)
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


def render_service(name: str, exposure: str, min_instances: int, max_instances: int, region: str,
                   image: str = PLACEHOLDER_IMAGE) -> str:
    todo = (f"      # TODO: build services/{name} and push it, then use that image.\n"
            if image == PLACEHOLDER_IMAGE else "")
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
{todo}      image = "{image}"
    }}
  }}
}}
'''


def render_env(name: str, value: str) -> str:
    return f"env {{\n  name  = \"{name}\"\n  value = {value}\n}}\n"


# ---- patching (edits on existing code) ------------------------------------
# Every provider module exposes these same functions; edits.py stays cloud-neutral.

def _app(doc, name: str) -> tuple[str, ...]:
    """The app's resource: a Cloud Run service, or a worker pool."""
    worker = ("resource", WORKER, name)
    return worker if doc.has_block(worker) else ("resource", SERVICE, name)


def _containers(doc, name: str) -> tuple[str, ...]:
    return _app(doc, name) + ("template", "containers")


def _app_type(resources: list[Resource], name: str) -> str:
    return WORKER if any((r.type, r.label) == (WORKER, name) for r in resources) else SERVICE


def _is_member(text: str, app: str) -> bool:
    return any(f"{t}.{app}." in text for t in APP_TYPES)


def _member(resources: list[Resource], app: str) -> str:
    return f'"serviceAccount:${{{_app_type(resources, app)}.{app}.template[0].service_account}}"'


def patch_exposure(doc, name: str, exposure: str):
    return doc.set_attribute(_app(doc, name), "ingress", f'"{INGRESS[exposure]}"')


def patch_scaling(doc, name: str, min_instances: int | None, max_instances: int | None):
    for attr, value in (("min_instance_count", min_instances), ("max_instance_count", max_instances)):
        if value is not None:
            doc = doc.set_attribute(_app(doc, name) + ("template", "scaling"), attr, str(int(value)))
    return doc


def patch_image(doc, name: str, image: str):
    return doc.set_attribute(_containers(doc, name), "image", f'"{image}"')


def patch_size(doc, name: str, size: str):
    return doc.set_attribute(("resource", DATABASE, name, "settings"), "tier", f'"{SIZE_TIER[size]}"')


def patch_link(doc, service: str, database: str, access: str, linked: bool, engine: str = "postgres"):
    if not linked:
        ref = atlas.connection_ref(database) if engine == "mongodb" else f"{DATABASE}.{database}.connection_name"
        doc = doc.append_child_block(_containers(doc, service), render_env(connection_env(database), ref))
    elif doc.has_block(_containers(doc, service)):
        doc = doc.remove_child_blocks(_containers(doc, service), "env", lambda t: f'"{access_env(database)}"' in t)
    return doc.append_child_block(_containers(doc, service), render_env(access_env(database), f'"{access}"'))


def patch_unlink(doc, service: str, database: str):
    if not doc.has_block(_containers(doc, service)):
        return doc
    refs, name = (f"{DATABASE}.{database}.", f"{atlas.CLUSTER}.{database}."), f'"{access_env(database)}"'
    return doc.remove_child_blocks(_containers(doc, service), "env", lambda t: any(r in t for r in refs) or name in t)


def remove_service(doc, name: str):
    return doc.remove_block(_app(doc, name))


def remove_database(doc, name: str, engine: str = "postgres"):
    return doc.remove_block(("resource", database_type(engine), name))


# ---- static sites, calls, third parties -------------------------------------

IAM_MEMBER = "google_storage_bucket_iam_member"
SITE_TYPES = (BUCKET, IAM_MEMBER)


def site_file(name: str) -> str:
    return f"{name}_site.tf"


def service_url(service: str) -> str:
    return f"{SERVICE}.{service}.uri"


def render_site(name: str, region: str) -> str:
    local = site_config_local(name)
    return f'''\
# Static site: built files go in this bucket; the app reads config.json at startup.
resource "{BUCKET}" "{name}" {{
  name                        = "${{var.project}}-{name}"
  location                    = "{region}"
  uniform_bucket_level_access = true

  website {{
    main_page_suffix = "index.html"
    not_found_page   = "index.html"
  }}
}}

resource "{IAM_MEMBER}" "{name}" {{
  bucket = {BUCKET}.{name}.name
  role   = "roles/storage.objectViewer"
  member = "allUsers"
}}

resource "{OBJECT}" "{local}" {{
  bucket  = {BUCKET}.{name}.name
  name    = "config.json"
  content = jsonencode(local.{local})
}}

locals {{
  {local} = {{}}
}}
'''


def render_secret(third_party: str) -> str:
    return f'''\
resource "{SECRET}" "{secret_label(third_party)}" {{
  secret_id = "{third_party}-api-key"

  replication {{
    auto {{}}
  }}
}}
'''


def _secret_env_block(third_party: str) -> str:
    return (
        f'env {{\n  name = "{secret_env(third_party)}"\n  value_source {{\n    secret_key_ref {{\n'
        f'      secret  = {SECRET}.{secret_label(third_party)}.secret_id\n      version = "latest"\n'
        f'    }}\n  }}\n}}\n'
    )


def patch_call(doc, source_kind: str, source: str, target: str):
    if source_kind == "static_site":
        return doc.set_object_key(("locals",), site_config_local(source), url_env(target), service_url(target))
    return doc.append_child_block(_containers(doc, source), render_env(url_env(target), service_url(target)))


def patch_uncall(doc, source_kind: str, source: str, target: str):
    ref = f"{SERVICE}.{target}."
    if source_kind == "static_site":
        return doc.remove_object_keys(("locals",), site_config_local(source), lambda k, v: ref in v)
    return doc.remove_child_blocks(_containers(doc, source), "env", lambda t: ref in t)


def patch_use(doc, service: str, third_party: str):
    return doc.append_child_block(_containers(doc, service), _secret_env_block(third_party))


def patch_drop(doc, service: str, env_names: list[str]):
    quoted = [f'"{n}"' for n in env_names]
    return doc.remove_child_blocks(_containers(doc, service), "env", lambda t: any(q in t for q in quoted))


def remove_secret(doc, label: str):
    return doc.remove_block(("resource", SECRET, label))


def remove_site(doc, name: str):
    for rtype, label in [(t, name) for t in SITE_TYPES] + [(OBJECT, site_config_local(name))]:
        if doc.has_block(("resource", rtype, label)):
            doc = doc.remove_block(("resource", rtype, label))
    try:
        doc = doc.remove_attribute(("locals",), site_config_local(name))
    except Exception:
        return doc
    return doc.remove_empty_blocks(("locals",))


# ---- caches -------------------------------------------------------------------

CACHE_MEMORY_GB = {"small": 1, "medium": 5, "large": 20}


def cache_file(name: str) -> str:
    return f"{name}_cache.tf"


def render_cache(name: str, size: str, region: str) -> str:
    return f'''\
# Redis cache (Memorystore). Private IP only: apps reach it through the VPC.
resource "{CACHE}" "{name}" {{
  name               = "{name}"
  tier               = "BASIC"
  memory_size_gb     = {CACHE_MEMORY_GB[size]}
  region             = "{region}"
  redis_version      = "REDIS_7_2"
  authorized_network = "projects/${{var.project}}/global/networks/default"
}}
'''


_VPC_ACCESS = """\
# Direct VPC egress: reach private IPs such as Memorystore's.
vpc_access {
  network_interfaces {
    network    = "default"
    subnetwork = "default"
  }
  egress = "PRIVATE_RANGES_ONLY"
}
"""


def patch_cache_size(doc, name: str, size: str):
    return doc.set_attribute(("resource", CACHE, name), "memory_size_gb", str(CACHE_MEMORY_GB[size]))


def patch_link_cache(doc, service: str, cache: str):
    if not doc.has_block(_app(doc, service) + ("template", "vpc_access")):
        doc = doc.append_child_block(_app(doc, service) + ("template",), _VPC_ACCESS)
    url = f'"redis://${{{CACHE}.{cache}.host}}:${{{CACHE}.{cache}.port}}"'
    return doc.append_child_block(_containers(doc, service), render_env(url_env(cache), url))


def patch_unlink_cache(doc, service: str, cache: str):
    ref = f"{CACHE}.{cache}."
    return doc.remove_child_blocks(_containers(doc, service), "env", lambda t: ref in t)


def remove_cache(doc, name: str):
    return doc.remove_block(("resource", CACHE, name))


# ---- buckets ------------------------------------------------------------------

READ_ROLE = "roles/storage.objectViewer"
BUCKET_ROLE = {"ro": READ_ROLE, "rw": "roles/storage.objectUser"}


def bucket_file(name: str) -> str:
    return f"{name}_bucket.tf"


def render_bucket(name: str, region: str) -> str:
    return f'''\
# Private bucket (files, uploads): apps get its name as {bucket_env(name)} and an IAM grant.
resource "{BUCKET}" "{name}" {{
  name                        = "${{var.project}}-{name}"
  location                    = "{region}"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
}}
'''


def grants(resources: list[Resource], service: str, bucket: str) -> list[Resource]:
    """The IAM grants giving this app access to this bucket."""
    return [r for r in resources if r.type == IAM_MEMBER
            and f"{BUCKET}.{bucket}." in str(r.body.get("bucket", ""))
            and _is_member(str(r.body.get("member", "")), service)]


def render_grant(resources: list[Resource], service: str, bucket: str, access: str) -> str | None:
    return f'''\
resource "{IAM_MEMBER}" "{service}_{bucket}" {{
  bucket = {BUCKET}.{bucket}.name
  role   = "{BUCKET_ROLE[access]}"
  member = {_member(resources, service)}
}}
'''


def patch_link_bucket(doc, service: str, bucket: str):
    return doc.append_child_block(_containers(doc, service), render_env(bucket_env(bucket), f"{BUCKET}.{bucket}.name"))


def patch_unlink_bucket(doc, service: str, bucket: str):
    ref = f"{BUCKET}.{bucket}."
    return doc.remove_child_blocks(_containers(doc, service), "env", lambda t: ref in t)


def remove_bucket(doc, name: str):
    return doc.remove_block(("resource", BUCKET, name))


# ---- queues: a Pub/Sub topic and its one subscription ---------------------------------

TOPIC = "google_pubsub_topic"
QUEUE = TOPIC  # the queue concept is read from its topic
SUBSCRIPTION = "google_pubsub_subscription"
TOPIC_IAM = "google_pubsub_topic_iam_member"
SUBSCRIPTION_IAM = "google_pubsub_subscription_iam_member"


def queue_file(name: str) -> str:
    return f"{name}_queue.tf"


def queue_env(queue: str, mode: str) -> str:
    return f"{env_prefix(queue)}_{'TOPIC' if mode == 'send' else 'SUBSCRIPTION'}"


def _subscriptions(resources: list[Resource]) -> dict[str, str]:
    """subscription label -> its topic's label."""
    out = {}
    for r in resources:
        if r.type == SUBSCRIPTION:
            m = re.search(rf"{TOPIC}\.([\w-]+)\.", str(r.body.get("topic", "")))
            if m:
                out[r.label] = m.group(1)
    return out


def _add_queues(graph: ConceptGraph, resources: list[Resource], envs: dict[str, list[EnvVar]]) -> None:
    topics = {r.label: r for r in resources if r.type == TOPIC}
    for label, r in topics.items():
        graph.add(Node.create(Kind.QUEUE, label, {}, [SourceRef(r.path, r.address)]))
    subs = {s: t for s, t in _subscriptions(resources).items() if t in topics}
    links: dict[str, dict[str, tuple[str, list[str]]]] = {}
    for service, vars_ in envs.items():
        found: dict[str, tuple[str, list[str]]] = {}
        for topic, names in env_refs(vars_, TOPIC, set(topics)).items():
            found[topic] = ("send", names)
        for sub, names in env_refs(vars_, SUBSCRIPTION, set(subs)).items():
            sent = found.get(subs[sub], ("", []))[1]
            found[subs[sub]] = ("receive", sorted(set(sent) | set(names)))
        links[service] = found
    add_queue_links(graph, links)


def render_queue(name: str, region: str) -> str:
    return f'''\
# Queue (Pub/Sub): apps send to the topic; the one subscription hands each message to one receiver.
resource "{TOPIC}" "{name}" {{
  name = "{name}"
}}

resource "{SUBSCRIPTION}" "{name}" {{
  name  = "{name}"
  topic = {TOPIC}.{name}.id
}}
'''


def queue_grants(resources: list[Resource], service: str, queue: str) -> list[Resource]:
    subs = {s for s, t in _subscriptions(resources).items() if t == queue}
    out = []
    for r in resources:
        if not _is_member(str(r.body.get("member", "")), service):
            continue
        if r.type == TOPIC_IAM and f"{TOPIC}.{queue}." in str(r.body.get("topic", "")):
            out.append(r)
        if r.type == SUBSCRIPTION_IAM and any(f"{SUBSCRIPTION}.{s}." in str(r.body.get("subscription", "")) for s in subs):
            out.append(r)
    return out


def render_queue_grant(resources: list[Resource], service: str, queue: str, mode: str) -> str | None:
    member = _member(resources, service)
    if mode == "send":
        return f'''\
resource "{TOPIC_IAM}" "{service}_{queue}" {{
  topic  = {TOPIC}.{queue}.id
  role   = "roles/pubsub.publisher"
  member = {member}
}}
'''
    return f'''\
resource "{SUBSCRIPTION_IAM}" "{service}_{queue}" {{
  subscription = {SUBSCRIPTION}.{queue}.id
  role         = "roles/pubsub.subscriber"
  member       = {member}
}}
'''


def patch_link_queue(doc, service: str, queue: str, mode: str):
    ref = f"{TOPIC}.{queue}.id" if mode == "send" else f"{SUBSCRIPTION}.{queue}.id"
    return doc.append_child_block(_containers(doc, service), render_env(queue_env(queue, mode), ref))


def patch_unlink_queue(doc, service: str, queue: str):
    refs = (f"{TOPIC}.{queue}.", f"{SUBSCRIPTION}.{queue}.")
    return doc.remove_child_blocks(_containers(doc, service), "env", lambda t: any(r in t for r in refs))


def remove_queue(doc, name: str):
    for rtype in (SUBSCRIPTION, TOPIC):
        if doc.has_block(("resource", rtype, name)):
            doc = doc.remove_block(("resource", rtype, name))
    return doc


# ---- workers: Cloud Run worker pools (no URL) -----------------------------------------

def render_worker(name: str, instances: int, region: str, image: str = PLACEHOLDER_IMAGE) -> str:
    todo = (f"      # TODO: build services/{name} and push it, then use that image.\n"
            if image == PLACEHOLDER_IMAGE else "")
    return f'''\
# Worker: runs all the time, has no URL (Cloud Run worker pool).
resource "{WORKER}" "{name}" {{
  name     = "{name}"
  location = "{region}"

  scaling {{
    manual_instance_count = {instances}
  }}

  template {{
    containers {{
{todo}      image = "{image}"
    }}
  }}
}}
'''


def patch_instances(doc, name: str, instances: int):
    return doc.set_attribute(("resource", WORKER, name, "scaling"), "manual_instance_count", str(int(instances)))
