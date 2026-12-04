"""Cloud-neutral reading of what an app's env vars point at.

Each provider turns its own Terraform into `EnvVar`s (per service) and
`config.json` keys (per static site); this module decides what they mean:

- the value references another app          -> CALL  (props: env)
- the value comes from a vault secret        -> USE of a third party (secret)
- the value is a plain http(s) URL literal   -> USE of a third party (no secret)
- anything else (LOG_LEVEL = "debug", ...)   -> ignored

Database env vars (`<DB>_DB_*`) are the provider's DB links and are skipped here.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Callable

from common_ground.concepts import ConceptGraph, Kind, Node, Relation, RelationKind, SourceRef

# Longest first: STRIPE_SECRET_KEY must lose "_SECRET_KEY", not just "_KEY".
_SUFFIXES = ("_ACCESS_TOKEN", "_SECRET_KEY", "_API_TOKEN", "_API_KEY", "_API_URL",
             "_TOKEN", "_SECRET", "_KEY", "_URL")


def third_party_name(env: str) -> str:
    for suffix in _SUFFIXES:
        if env.endswith(suffix) and len(env) > len(suffix):
            env = env[: -len(suffix)]
            break
    return env.lower().replace("_", "-")


def env_prefix(name: str) -> str:
    return name.upper().replace("-", "_")


def url_env(app: str) -> str:
    return f"{env_prefix(app)}_URL"


def secret_env(third_party: str) -> str:
    return f"{env_prefix(third_party)}_API_KEY"


def secret_label(third_party: str) -> str:
    return f"{third_party.replace('-', '_')}_api_key"


def site_config_local(site: str) -> str:
    """The local map a generated site's config.json is encoded from."""
    return f"{site.replace('-', '_')}_config"


@dataclass(frozen=True)
class EnvVar:
    name: str
    value: str  # unquoted literal, or an expression such as "${aws_ecs_service.x.name}"
    secret: str | None = None  # label of the vault secret it reads from, if any


def _is_url_literal(value: str) -> bool:
    return bool(re.match(r"^https?://", value)) and "${" not in value


def _refs(text: str, rtype: str) -> list[str]:
    return re.findall(rf"{re.escape(rtype)}\.([\w-]+)", text)


APP_KINDS = (Kind.SERVICE, Kind.WORKER, Kind.JOB)


def app_id(graph: ConceptGraph, name: str) -> str:
    """An app is a service, a worker or a job; their names are unique across all three."""
    for kind in (Kind.WORKER, Kind.JOB):
        if graph.has(f"{kind}:{name}"):
            return f"{kind}:{name}"
    return f"{Kind.SERVICE}:{name}"


# ---- cron schedules: 5 fields, UTC, the subset both Cloud Scheduler and EventBridge run ----

_CRON_FIELDS = (("minute", 0, 59), ("hour", 0, 23), ("day of month", 1, 31), ("month", 1, 12), ("weekday", 0, 6))
_CRON_TOKEN = re.compile(r"^(\*|\d+(?:-\d+)?)(?:/(\d+))?$")


def cron_error(schedule: str) -> str | None:
    """Why this cron can't run on every cloud, or None. "" means on demand: no schedule."""
    if schedule == "":
        return None
    fields = schedule.split()
    if len(fields) != 5:
        return "use 5 fields: minute hour day-of-month month weekday (e.g. 0 3 * * *)"
    for value, (name, lo, hi) in zip(fields, _CRON_FIELDS):
        for token in value.split(","):
            m = _CRON_TOKEN.match(token)
            if not m:
                return f"{name} {value!r}: use numbers, ranges (1-5), lists (1,3) or steps (*/15)"
            if name == "weekday" and m.group(2):
                return f"weekday {value!r}: no steps on weekdays"
            numbers = [int(n) for n in re.findall(r"\d+", m.group(1))]
            if any(n < lo or n > hi for n in numbers):
                return f"{name} {value!r}: between {lo} and {hi}"
    if fields[2] != "*" and fields[4] != "*":
        return "set a day of month or a weekday, not both (AWS can't run both)"
    return None


def add_app_relations(
    graph: ConceptGraph,
    envs_by_service: dict[str, list[EnvVar]],
    configs_by_site: dict[str, list[tuple[str, str]]],
    service_type: str,
    secrets: dict[str, SourceRef],
) -> None:
    """Add calls and third parties. `secrets`: vault secret label -> where it is declared."""
    services = {n.name for n in graph.nodes_at(1) if n.kind is Kind.SERVICE}
    databases = {n.name for n in graph.nodes_at(1) if n.kind is Kind.DATABASE}
    db_prefixes = tuple(f"{env_prefix(d)}_DB_" for d in databases)

    def add_calls(source_id: str, pairs: list[tuple[str, str]]) -> None:
        calls: dict[str, set[str]] = defaultdict(set)
        for env, value in pairs:
            for target in _refs(value, service_type):
                if target in services and f"service:{target}" != source_id:
                    calls[target].add(env)
        for target, envs in sorted(calls.items()):
            graph.link(Relation(RelationKind.CALL, source_id, f"service:{target}", {"env": sorted(envs)}))

    uses: dict[tuple[str, str], list[EnvVar]] = defaultdict(list)
    for service, envs in envs_by_service.items():
        sid = app_id(graph, service)
        add_calls(sid, [(e.name, e.value) for e in envs if e.secret is None])
        for e in envs:
            if e.name.startswith(db_prefixes) or _refs(e.value, service_type) or "${" in e.value:
                continue  # a DB link, a call, or a reference to some other resource: not a third party
            if e.secret is not None or _is_url_literal(e.value):
                name = third_party_name(e.name)
                if name:
                    uses[(sid, name)].append(e)

    for site, pairs in configs_by_site.items():
        add_calls(f"static_site:{site}", pairs)

    refs: dict[str, set[SourceRef]] = defaultdict(set)
    for (_, name), envs in uses.items():
        refs[name] |= {secrets[e.secret] for e in envs if e.secret in secrets}
    for name in sorted(refs):
        graph.add(Node.create(Kind.THIRD_PARTY, name, {},
                              sorted(refs[name], key=lambda r: (r.path, r.address))))
    for (sid, name), envs in sorted(uses.items()):
        graph.link(Relation(RelationKind.USE, sid, f"third_party:{name}",
                            {"env": sorted({e.name for e in envs}),
                             "secret": any(e.secret is not None for e in envs)}))


def config_keys(content: str, service_type: str, locals_: dict | None = None) -> list[tuple[str, str]]:
    """config.json content -> [(key, expr)] for keys whose value references an app.

    Content is either inline, `jsonencode({ ORDERS_URL = <expr> })`, or a local
    map, `jsonencode(local.web_config)` (what Common Ground writes).
    """
    m = re.search(r"jsonencode\(local\.(\w+)\)", content)
    if m and locals_ is not None:
        value = locals_.get(m.group(1), ({}, ""))[0]
        pairs = [(k, str(v)) for k, v in value.items()] if isinstance(value, dict) else []
    else:
        pairs = re.findall(r"(\w+)\s*=\s*(\"[^\"]*\"|[^,}\s]+)", content)
    return [(k, v) for k, v in pairs if _refs(v, service_type)]


def add_cache_links(graph: ConceptGraph, envs_by_service: dict[str, list[EnvVar]], cache_type: str,
                    caches: set[str]) -> None:
    """An env var whose value references a cache links the service to it (props: env)."""
    for service, envs in envs_by_service.items():
        found: dict[str, set[str]] = defaultdict(set)
        for e in envs:
            for cache in _refs(e.value, cache_type):
                if cache in caches:
                    found[cache].add(e.name)
        for cache, names in sorted(found.items()):
            graph.link(Relation(RelationKind.LINK, app_id(graph, service), f"cache:{cache}", {"env": sorted(names)}))


def bucket_env(bucket: str) -> str:
    return f"{env_prefix(bucket)}_BUCKET"


def env_refs(envs: list[EnvVar], rtype: str, labels: set[str]) -> dict[str, list[str]]:
    """Which of `labels` (resources of `rtype`) each env var points at: label -> env names."""
    found: dict[str, set[str]] = defaultdict(set)
    for e in envs:
        for label in _refs(e.value, rtype):
            if label in labels:
                found[label].add(e.name)
    return {label: sorted(names) for label, names in sorted(found.items())}


def add_bucket_links(graph: ConceptGraph, envs_by_service: dict[str, list[EnvVar]], bucket_type: str,
                     buckets: set[str], access) -> None:
    """An env var naming a bucket links the app to it. `access(service, bucket)` reads its IAM grant."""
    for service, envs in envs_by_service.items():
        for bucket, names in env_refs(envs, bucket_type, buckets).items():
            graph.link(Relation(RelationKind.LINK, app_id(graph, service), f"bucket:{bucket}",
                                {"access": access(service, bucket), "env": names}))


QUEUE_MODES = ("send", "receive")


def add_queue_links(graph: ConceptGraph, links: dict[str, dict[str, tuple[str, list[str]]]], kind: str = "queue") -> None:
    """links: service -> queue (or topic) -> (mode, env names)."""
    for service, queues in links.items():
        for queue, (mode, names) in sorted(queues.items()):
            graph.link(Relation(RelationKind.LINK, app_id(graph, service), f"{kind}:{queue}", {"mode": mode, "env": names}))


TOPIC_MODES = ("publish", "subscribe")


def add_topic_links(graph: ConceptGraph, links: dict[str, list[tuple[str, str, list[str]]]]) -> None:
    """links: app -> [(topic, mode, env names)]. An app may both publish to a topic and subscribe to it: one link each."""
    for app, found in links.items():
        for topic, mode, names in sorted(found):
            graph.link(Relation(RelationKind.LINK, app_id(graph, app), f"topic:{topic}", {"mode": mode, "env": names}))


@dataclass(frozen=True)
class ApiGatewayState:
    """Everything an API gateway's code is written from."""

    name: str
    keys: bool
    quota: int  # requests per minute for each key; 0 = no limit
    routes: tuple[tuple[str, str], ...] = ()  # (path, service name)


@dataclass(frozen=True)
class Companion:
    """An extra Terraform provider some concepts need (e.g. Google's beta provider): written with the first
    of them, removed with the last. Joins the module's one required_providers block when there is one."""

    file: str
    render: Callable[[str, bool], str]  # (region, with its own required_providers block) -> text
    require: Callable  # doc -> doc, adding it to an existing required_providers block
    unrequire: Callable


@dataclass(frozen=True)
class GatewayState:
    """Everything a gateway's code is written from: providers render it, edits.py builds it from the graph."""

    name: str
    cdn: bool
    routes: tuple[tuple[str, str, str], ...] = ()  # (path, target kind, target name)
    hosts: tuple[str, ...] = ()  # names pointing at it
