"""GCP mapping: Cloud Run ↔ Service, Cloud SQL / MongoDB Atlas ↔ Database."""

from __future__ import annotations

import json
import re
from pathlib import Path

from common_ground.concepts import ConceptGraph, Kind, Node, Relation, RelationKind, SourceRef
from common_ground.config import Config
from common_ground.providers import atlas, gcp_edge
from common_ground.providers.gcp_edge import (API_GATEWAY, DOMAIN, GATEWAY, api_gateway_file,  # noqa: F401  (provider API)
                                              companion, domain_file, gateway_file, remove_domain, remove_record,
                                              render_api_gateway, render_domain, render_gateway, render_record)
from common_ground.providers.common import (EnvVar, add_app_relations, app_id, add_bucket_links, add_cache_links, add_queue_links, add_topic_links,
                                            bucket_env, env_prefix, env_refs,
                                            config_keys, secret_env,
                                            secret_label, site_config_local, url_env)
from common_ground.hcl_patch import PatchError
from common_ground.stack import detect_framework, detect_site_framework, detect_ui
from common_ground.terraform import Resource, block, unquote

SERVICE = "google_cloud_run_v2_service"
WORKER = "google_cloud_run_v2_worker_pool"
JOB = "google_cloud_run_v2_job"
APP_TYPES = (SERVICE, WORKER, JOB)
DATABASE = "google_sql_database_instance"
BUCKET = "google_storage_bucket"
OBJECT = "google_storage_bucket_object"
SECRET = "google_secret_manager_secret"
CACHE = "google_redis_instance"
TF_PROVIDER = "google"
KINDS = frozenset(Kind)  # every concept

_INTERNAL_INGRESS = {"INGRESS_TRAFFIC_INTERNAL_ONLY", "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"}
# Cloud Run defaults when the scaling block is absent.
_DEFAULT_MIN, _DEFAULT_MAX = 0, 100


# An internal service behind an API gateway must take traffic from outside (only the gateway may call it):
# this label keeps it internal on the canvas.
EXPOSURE_LABEL = '"common-ground-exposure"'


def _labelled_internal(r: Resource) -> bool:
    labels = r.body.get("labels", {})
    return isinstance(labels, dict) and unquote(labels.get(EXPOSURE_LABEL, labels.get("common-ground-exposure", ""))) == "internal"


def _service(r: Resource, repo: Path, config: Config) -> Node:
    scaling = block(r.body, "template", "scaling")
    ingress = unquote(r.body.get("ingress", '"INGRESS_TRAFFIC_ALL"'))
    return Node.create(
        Kind.SERVICE,
        r.label,
        {
            "framework": detect_framework(repo / config.paths.services / r.label),
            "exposure": "internal" if ingress in _INTERNAL_INGRESS or _labelled_internal(r) else "public",
            "min_instances": int(scaling.get("min_instance_count", _DEFAULT_MIN)),
            "max_instances": int(scaling.get("max_instance_count", _DEFAULT_MAX)),
            "ui": detect_ui(repo / config.paths.services / r.label),
            "image": unquote(block(r.body, "template", "containers").get("image", '""')),
        },
        [SourceRef(r.path, r.address)],
    )


def _template(r: Resource) -> dict:
    """Where the containers are: a job nests them one level deeper (template.template)."""
    return block(r.body, "template", "template") if r.type == JOB else block(r.body, "template")


def _job(r: Resource, resources: list[Resource]) -> Node:
    schedule = next((unquote(s.body.get("schedule", '""')) for s in resources
                     if s.type == SCHEDULER and f"{JOB}.{r.label}." in json.dumps(s.body)), "")
    return Node.create(
        Kind.JOB, r.label,
        {"schedule": schedule, "image": unquote(block(_template(r), "containers").get("image", '""'))},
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
    for containers in _template(r).get("containers", []):
        for env in containers.get("env", []):
            out[unquote(env.get("name", '""'))] = unquote(env.get("value", '""'))
    return out


def _env_vars(r: Resource) -> list[EnvVar]:
    out: list[EnvVar] = []
    for containers in _template(r).get("containers", []):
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
    jobs = [r for r in resources if r.type == JOB]
    for r in jobs:
        graph.add(_job(r, resources))
    apps = services + workers + jobs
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
    _add_topics(graph, resources, envs)
    configs = _add_sites(graph, resources, locals_, repo, config)
    secrets = {r.label: SourceRef(r.path, r.address) for r in resources if r.type == SECRET}
    add_app_relations(graph, envs, configs, SERVICE, secrets)
    gcp_edge.add_edge(graph, resources, locals_)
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
''' + ("\n" + render_open_invoker(name) if exposure == "public" else "")


RUN_INVOKER = "google_cloud_run_v2_service_iam_member"


def render_open_invoker(name: str) -> str:
    """Anyone may call the service: its ingress still decides where traffic may come from."""
    return f'''\
# Anyone may call {name}; its ingress decides from where.
resource "{RUN_INVOKER}" "{name}_public" {{
  name     = {SERVICE}.{name}.name
  location = {SERVICE}.{name}.location
  role     = "roles/run.invoker"
  member   = "allUsers"
}}
'''


def _open_invoker(doc, name: str, on: bool):
    key = ("resource", RUN_INVOKER, f"{name}_public")
    if on and not doc.has_block(key):
        return doc.append_block(render_open_invoker(name))
    if not on and doc.has_block(key):
        return doc.remove_block(key)
    return doc


def render_env(name: str, value: str) -> str:
    return f"env {{\n  name  = \"{name}\"\n  value = {value}\n}}\n"


# ---- patching (edits on existing code) ------------------------------------
# Every provider module exposes these same functions; edits.py stays cloud-neutral.

def _app(doc, name: str) -> tuple[str, ...]:
    """The app's resource: a Cloud Run service, a worker pool or a job."""
    for rtype in (WORKER, JOB):
        if doc.has_block(("resource", rtype, name)):
            return ("resource", rtype, name)
    return ("resource", SERVICE, name)


def _app_template(doc, name: str) -> tuple[str, ...]:
    app = _app(doc, name)
    return app + (("template", "template") if app[1] == JOB else ("template",))


def _containers(doc, name: str) -> tuple[str, ...]:
    return _app_template(doc, name) + ("containers",)


def _app_type(resources: list[Resource], name: str) -> str:
    return next((r.type for r in resources if r.label == name and r.type in (WORKER, JOB)), SERVICE)


def _is_member(text: str, app: str) -> bool:
    return any(f"{t}.{app}." in text for t in APP_TYPES)


def _member(resources: list[Resource], app: str) -> str:
    rtype = _app_type(resources, app)
    template = "template[0].template[0]" if rtype == JOB else "template[0]"
    return f'"serviceAccount:${{{rtype}.{app}.{template}.service_account}}"'


def patch_exposure(doc, name: str, exposure: str, behind_gateway: bool = False, behind_api: bool = False):
    """An internal service behind a gateway lets the load balancer in, and nothing else from outside. Behind an
    API gateway it takes traffic from anywhere (only the gateway may call it) and a label keeps it internal."""
    internal = exposure == "internal"
    if internal and behind_api:
        ingress = "INGRESS_TRAFFIC_ALL"
    elif internal and behind_gateway:
        ingress = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
    else:
        ingress = INGRESS[exposure]
    path = _app(doc, name)
    doc = doc.set_attribute(path, "ingress", f'"{ingress}"')
    doc = _exposure_label(doc, path, internal and behind_api)
    # the load balancer doesn't sign its requests: behind a gateway, anyone may call (ingress limits it to the LB)
    return _open_invoker(doc, name, not internal or behind_gateway)


def _exposure_label(doc, path, on: bool):
    try:
        doc._object(path, "labels")
        has = True
    except PatchError:
        has = False
    if on:
        return (doc.set_object_key(path, "labels", EXPOSURE_LABEL, '"internal"') if has
                else doc.set_attribute(path, "labels", f'{{ {EXPOSURE_LABEL} = "internal" }}'))
    if not has:
        return doc
    keys = [k for k, _ in doc._elems(doc._object(path, "labels"))]
    if not any("common-ground-exposure" in k for k in keys):
        return doc
    if len(keys) == 1:  # only ours: the attribute goes
        return doc.remove_attribute(path, "labels")
    return doc.remove_object_keys(path, "labels", lambda k, v: "common-ground-exposure" in k)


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
    return _open_invoker(doc.remove_block(_app(doc, name)), name, False)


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
    if not doc.has_block(_app_template(doc, service) + ("vpc_access",)):
        doc = doc.append_child_block(_app_template(doc, service), _VPC_ACCESS)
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
    topics = {r.label: r for r in resources if r.type == TOPIC and not _is_fanout(r)}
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


# ---- topics (fan-out): a labelled Pub/Sub topic, one subscription per subscriber ------

TOPIC_LABEL = '"common-ground" = "topic"'


def _is_fanout(r: Resource) -> bool:
    labels = json.dumps(r.body.get("labels", {}))
    return "common-ground" in labels and "topic" in labels


def topic_file(name: str) -> str:
    return f"{name}_topic.tf"


def topic_env(topic: str, mode: str) -> str:
    return f"{env_prefix(topic)}_{'TOPIC' if mode == 'publish' else 'SUBSCRIPTION'}"


def _add_topics(graph: ConceptGraph, resources: list[Resource], envs: dict[str, list[EnvVar]]) -> None:
    topics = {r.label: r for r in resources if r.type == TOPIC and _is_fanout(r)}
    for label, r in topics.items():
        graph.add(Node.create(Kind.TOPIC, label, {}, [SourceRef(r.path, r.address)]))
    subs = {s: t for s, t in _subscriptions(resources).items() if t in topics}
    links: dict[str, list[tuple[str, str, list[str]]]] = {}
    for app, vars_ in envs.items():
        links[app] = [(topic, "publish", names) for topic, names in env_refs(vars_, TOPIC, set(topics)).items()]
        links[app] += [(subs[sub], "subscribe", names) for sub, names in env_refs(vars_, SUBSCRIPTION, set(subs)).items()]
    add_topic_links(graph, links)


def render_topic(name: str, region: str) -> str:
    return f'''\
# Topic (Pub/Sub): every subscriber gets its own copy of each message.
resource "{TOPIC}" "{name}" {{
  name   = "{name}"
  labels = {{ {TOPIC_LABEL} }}
}}
'''


def _own_subscription(topic: str, app: str) -> str:
    return f"{topic}_{app}"


def topic_grants(resources: list[Resource], app: str, topic: str, mode: str | None = None) -> list[Resource]:
    """The app's grants on the topic, and the subscription it reads from (it goes with the link); of one mode, or both."""
    subs = {s for s, t in _subscriptions(resources).items() if t == topic}
    grants = [r for r in resources if _is_member(str(r.body.get("member", "")), app)
              and ((mode != "subscribe" and r.type == TOPIC_IAM and f"{TOPIC}.{topic}." in str(r.body.get("topic", "")))
                   or (mode != "publish" and r.type == SUBSCRIPTION_IAM
                       and any(f"{SUBSCRIPTION}.{s}." in str(r.body.get("subscription", "")) for s in subs)))]
    mine = {s for s in subs if any(f"{SUBSCRIPTION}.{s}." in str(g.body.get("subscription", "")) for g in grants)}
    return grants + [r for r in resources if r.type == SUBSCRIPTION and r.label in mine]


def render_topic_link(resources: list[Resource], app: str, topic: str, mode: str) -> str | None:
    member = _member(resources, app)
    if mode == "publish":
        return f'''\
resource "{TOPIC_IAM}" "{app}_{topic}" {{
  topic  = {TOPIC}.{topic}.id
  role   = "roles/pubsub.publisher"
  member = {member}
}}
'''
    sub = _own_subscription(topic, app)
    return f'''\
# {app}'s own subscription: it gets a copy of every message published to {topic}.
resource "{SUBSCRIPTION}" "{sub}" {{
  name  = "{topic}-{app}"
  topic = {TOPIC}.{topic}.id
}}

resource "{SUBSCRIPTION_IAM}" "{app}_{topic}" {{
  subscription = {SUBSCRIPTION}.{sub}.id
  role         = "roles/pubsub.subscriber"
  member       = {member}
}}
'''


def patch_link_topic(doc, app: str, topic: str, mode: str):
    ref = f"{TOPIC}.{topic}.id" if mode == "publish" else f"{SUBSCRIPTION}.{_own_subscription(topic, app)}.id"
    return doc.append_child_block(_containers(doc, app), render_env(topic_env(topic, mode), ref))


def patch_unlink_topic(doc, resources: list[Resource], app: str, topic: str, mode: str | None = None):
    subs = [s for s, t in _subscriptions(resources).items() if t == topic]
    refs = ([f"{TOPIC}.{topic}."] if mode != "subscribe" else []) + ([f"{SUBSCRIPTION}.{s}." for s in subs] if mode != "publish" else [])
    return doc.remove_child_blocks(_containers(doc, app), "env", lambda t: any(r in t for r in refs))


def remove_topic(doc, name: str):
    return doc.remove_block(("resource", TOPIC, name))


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


# ---- jobs: a Cloud Run job, and a Cloud Scheduler job when it runs on a schedule ----------

SCHEDULER = "google_cloud_scheduler_job"
SERVICE_ACCOUNT = "google_service_account"
JOB_IAM = "google_cloud_run_v2_job_iam_member"


def _scheduler_account(name: str) -> str:
    return f"{name[:24].rstrip('-')}-sched"  # 6 to 30 characters


def render_schedule(name: str, schedule: str, region: str) -> str:
    return f'''\
# Runs the {name} job on a schedule (cron, UTC).
resource "{SCHEDULER}" "{name}" {{
  name     = "{name}"
  region   = "{region}"
  schedule = "{schedule}"

  http_target {{
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/${{{JOB}.{name}.id}}:run"

    oauth_token {{
      service_account_email = {SERVICE_ACCOUNT}.{name}_scheduler.email
    }}
  }}
}}

resource "{SERVICE_ACCOUNT}" "{name}_scheduler" {{
  account_id   = "{_scheduler_account(name)}"
  display_name = "Starts the {name} job"
}}

resource "{JOB_IAM}" "{name}_scheduler" {{
  name     = {JOB}.{name}.name
  location = {JOB}.{name}.location
  role     = "roles/run.invoker"
  member   = "serviceAccount:${{{SERVICE_ACCOUNT}.{name}_scheduler.email}}"
}}
'''


def render_job(name: str, schedule: str, region: str, image: str = PLACEHOLDER_IMAGE) -> str:
    todo = (f"        # TODO: build services/{name} and push it, then use that image.\n"
            if image == PLACEHOLDER_IMAGE else "")
    job = f'''\
# Job: runs to completion, then stops. Start it by hand, or on a schedule.
resource "{JOB}" "{name}" {{
  name     = "{name}"
  location = "{region}"

  template {{
    template {{
      containers {{
{todo}        image = "{image}"
      }}
    }}
  }}
}}
'''
    return job + ("\n" + render_schedule(name, schedule, region) if schedule else "")


def _schedule_blocks(name: str) -> list[tuple[str, ...]]:
    return [("resource", SCHEDULER, name), ("resource", SERVICE_ACCOUNT, f"{name}_scheduler"),
            ("resource", JOB_IAM, f"{name}_scheduler")]


def patch_schedule(doc, name: str, schedule: str, region: str):
    scheduled = doc.has_block(("resource", SCHEDULER, name))
    if scheduled and schedule:
        return doc.set_attribute(("resource", SCHEDULER, name), "schedule", f'"{schedule}"')
    if scheduled:
        for path in _schedule_blocks(name):
            if doc.has_block(path):
                doc = doc.remove_block(path)
        return doc
    return doc.append_block(render_schedule(name, schedule, region)) if schedule else doc


def remove_job(doc, name: str):
    return patch_schedule(doc, name, "", "").remove_block(("resource", JOB, name))
