"""Concept-level edits applied to the code.

Each edit: validate against the current graph -> predict the resulting graph
-> write the files -> re-extract. If the code doesn't read back as exactly
the predicted graph, every file is restored. The code stays the truth.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from common_ground.concepts import ConceptGraph, Kind, Node, Relation, RelationKind, SourceRef, UnknownNode
from common_ground.config import Config, load
from common_ground.extract import ExtractError, extract
from common_ground import providers
from common_ground.providers import atlas
from common_ground import skeletons
from common_ground.hcl_patch import HclDocument, PatchError
from common_ground.providers.common import APP_KINDS, QUEUE_MODES, TOPIC_MODES, ApiGatewayState, GatewayState, bucket_env, cron_error, secret_env, secret_label, url_env
from common_ground.terraform import has_provider, read_dir

NAME = re.compile(r"^[a-z][a-z0-9-]{0,48}$")
RESERVED = {"providers"}
ENGINES = ("postgres", "mysql", "mongodb")  # mongodb: on Atlas, in your cloud
ACCESS = ("rw", "ro")
EXPOSURES = ("public", "internal")
SIZES = ("small", "medium", "large")


class EditError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AddDatabase:
    name: str
    engine: str
    size: str = "small"


@dataclass(frozen=True)
class AddService:
    name: str
    framework: str
    exposure: str = "internal"
    min_instances: int = 0
    max_instances: int = 3
    image: str | None = None  # the image your CI pushes; None runs the provider's sample image


@dataclass(frozen=True)
class Link:
    """Create a service -> database link, or change its access."""

    service: str
    database: str
    access: str = "rw"


@dataclass(frozen=True)
class Unlink:
    service: str
    database: str


@dataclass(frozen=True)
class SetStack:
    """Change stack properties of an existing node."""

    node_id: str
    props: dict


@dataclass(frozen=True)
class Remove:
    node_id: str


@dataclass(frozen=True)
class AddStaticSite:
    """A client-side app: static files in a public bucket, configured by config.json."""

    name: str
    framework: str = "html"


@dataclass(frozen=True)
class Call:
    """source (service or static site id) calls target (service id): it gets the target's URL."""

    source: str
    target: str


@dataclass(frozen=True)
class Uncall:
    source: str
    target: str


@dataclass(frozen=True)
class UseThirdParty:
    """The service gets <NAME>_API_KEY from a vault secret, created if missing."""

    service: str
    third_party: str


@dataclass(frozen=True)
class DropThirdParty:
    service: str
    third_party: str


@dataclass(frozen=True)
class AddCache:
    name: str
    size: str = "small"
    engine: str = "redis"


@dataclass(frozen=True)
class LinkCache:
    """The service gets <CACHE>_URL (redis://host:port)."""

    service: str
    cache: str


@dataclass(frozen=True)
class UnlinkCache:
    service: str
    cache: str


@dataclass(frozen=True)
class AddBucket:
    name: str


@dataclass(frozen=True)
class LinkBucket:
    """The service gets <BUCKET>_BUCKET and an IAM grant: ro (read) or rw. Linking again changes the access."""

    service: str
    bucket: str
    access: str = "rw"


@dataclass(frozen=True)
class UnlinkBucket:
    service: str
    bucket: str


@dataclass(frozen=True)
class AddWorker:
    """A long-running app with no URL (Cloud Run worker pool, ECS service without load balancer)."""

    name: str
    instances: int = 1
    image: str | None = None  # the image your CI pushes; None runs the provider's sample image


@dataclass(frozen=True)
class AddJob:
    """An app that runs to completion: started by hand (schedule "") or on a cron schedule, in UTC."""

    name: str
    schedule: str = ""
    image: str | None = None  # the image your CI pushes; None runs the provider's sample image


@dataclass(frozen=True)
class AddQueue:
    name: str


@dataclass(frozen=True)
class LinkQueue:
    """The service sends to the queue or receives from it, with an IAM grant. Linking again changes the mode."""

    service: str
    queue: str
    mode: str = "send"


@dataclass(frozen=True)
class UnlinkQueue:
    service: str
    queue: str


@dataclass(frozen=True)
class AddTopic:
    """Fan-out: every subscriber gets its own copy of each message."""

    name: str


@dataclass(frozen=True)
class LinkTopic:
    """The app publishes to the topic, or subscribes to it with its own subscription. It may do both: link once per mode."""

    service: str
    topic: str
    mode: str = "publish"


@dataclass(frozen=True)
class UnlinkTopic:
    """Drops one mode of the link (publish or subscribe), or the whole link when no mode is given."""

    service: str
    topic: str
    mode: str | None = None


@dataclass(frozen=True)
class AddGateway:
    """One public address in front of apps and sites; `cdn` caches what they serve at the edge."""

    name: str
    cdn: bool = False


@dataclass(frozen=True)
class AddApiGateway:
    """The public face of your APIs: callers need an API key (`keys`), and each key gets `quota` requests a
    minute (0 = no limit). It routes paths to services."""

    name: str
    keys: bool = True
    quota: int = 0


@dataclass(frozen=True)
class Route:
    """The gateway (or API gateway) sends requests under `path` to a service, or for a gateway a static site.
    On a gateway "/" = everything not routed elsewhere, so it comes first. Routing the same target again
    changes its path."""

    gateway: str
    target: str  # node id: service:<name> or static_site:<name>
    path: str = "/"


@dataclass(frozen=True)
class Unroute:
    gateway: str
    target: str


@dataclass(frozen=True)
class AddDomain:
    name: str
    dns_name: str  # example.com


@dataclass(frozen=True)
class PointDomain:
    """A name in the domain points at the gateway ("" = the domain itself); the gateway then serves HTTPS
    for it. Pointing again changes the name."""

    domain: str
    gateway: str
    subdomain: str = ""


@dataclass(frozen=True)
class UnpointDomain:
    domain: str
    gateway: str


Edit = (AddDatabase | AddService | Link | Unlink | SetStack | Remove
        | AddStaticSite | Call | Uncall | UseThirdParty | DropThirdParty | AddCache | LinkCache | UnlinkCache
        | AddBucket | LinkBucket | UnlinkBucket | AddQueue | LinkQueue | UnlinkQueue | AddWorker | AddJob | AddTopic | LinkTopic | UnlinkTopic
        | AddGateway | Route | Unroute | AddDomain | PointDomain | UnpointDomain | AddApiGateway)

# Changing these would mean rewriting app code or migrating data: not an infra edit.
_IMMUTABLE = {Kind.SERVICE: {"framework"}, Kind.DATABASE: {"engine"},
              Kind.STATIC_SITE: {"framework"}, Kind.THIRD_PARTY: set(), Kind.CACHE: {"engine"}, Kind.BUCKET: set(), Kind.QUEUE: set(), Kind.WORKER: set(), Kind.JOB: set(), Kind.TOPIC: set(),
              Kind.GATEWAY: set(), Kind.DOMAIN: {"dns_name"}, Kind.API_GATEWAY: set()}
_SETTABLE = {Kind.SERVICE: {"exposure", "min_instances", "max_instances", "image"}, Kind.DATABASE: {"size"},
             Kind.STATIC_SITE: set(), Kind.THIRD_PARTY: set(), Kind.CACHE: {"size"}, Kind.BUCKET: set(), Kind.QUEUE: set(), Kind.WORKER: {"instances", "image"},
             Kind.JOB: {"schedule", "image"}, Kind.TOPIC: set(), Kind.GATEWAY: {"cdn"}, Kind.DOMAIN: set(),
             Kind.API_GATEWAY: {"keys", "quota"}}


@dataclass
class EditResult:
    created: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class _Plan:
    writes: dict[str, str | None]  # repo-relative path -> new text (None = delete)
    expected: ConceptGraph
    notes: list[str] = field(default_factory=list)


# ---- validation helpers ---------------------------------------------------


def _check_name(name: str) -> None:
    if not NAME.match(name) or name in RESERVED:
        raise EditError("INVALID_NAME", f"{name!r}: use lowercase letters, digits and '-', starting with a letter")


def _check_choice(field_name: str, value: str, allowed: tuple[str, ...]) -> None:
    if value not in allowed:
        raise EditError("INVALID_VALUE", f"{field_name}={value!r}; allowed: {', '.join(allowed)}")


_REPO = re.compile(r"^[a-z0-9]+(?:[._\-/:][a-z0-9]+)*$")  # registry host[:port]/path, lowercase
_TAG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]{0,127}$")
_DIGEST = re.compile(r"^sha256:[a-f0-9]+$")


def _check_image(image: str) -> None:
    """A container image reference: repo[:tag][@sha256:digest]."""
    ref, _, digest = image.partition("@")
    slash = ref.rfind("/")
    colon = ref.rfind(":")
    repo, tag = (ref[:colon], ref[colon + 1:]) if colon > slash else (ref, "")
    if not (_REPO.match(repo) and (not tag or _TAG.match(tag)) and (not digest or _DIGEST.match(digest))):
        raise EditError("INVALID_VALUE", f"image={image!r}: expected registry/path/name[:tag][@sha256:digest], lowercase path")


_MESSAGE_KINDS = (Kind.QUEUE, Kind.TOPIC)
_FRONTS = (Kind.GATEWAY, Kind.API_GATEWAY)  # what routes requests to apps


def _check_new(graph: ConceptGraph, node_id: str) -> None:
    kind, name = node_id.split(":", 1)
    # apps (services, workers, jobs) share one name space: env vars and resources are named after the app
    ids = [f"{k}:{name}" for k in APP_KINDS] if kind in APP_KINDS else [node_id]
    # queues and topics too: on GCP both are Pub/Sub topics named after them
    ids = [f"{k}:{name}" for k in _MESSAGE_KINDS] if kind in _MESSAGE_KINDS else ids
    # gateways and API gateways too: a route names its gateway by name
    ids = [f"{k}:{name}" for k in _FRONTS] if kind in _FRONTS else ids
    for i in ids:
        if graph.has(i):
            raise EditError("ALREADY_EXISTS", f"{i} already exists")


def _app(graph: ConceptGraph, name: str) -> Node:
    """A service, a worker or a job, by name."""
    for kind in APP_KINDS:
        if graph.has(f"{kind}:{name}"):
            return graph.get(f"{kind}:{name}")
    raise EditError("UNKNOWN_NODE", f"no service, worker or job named {name}")


def _check_schedule(schedule: str) -> None:
    error = cron_error(schedule)
    if error:
        raise EditError("INVALID_VALUE", f"schedule={schedule!r}: {error}")


def _check_free(repo: Path, rel: str) -> None:
    if (repo / rel).exists():
        raise EditError("PATH_TAKEN", f"{rel} already exists and was not created by Common Ground")


def _prov(config: Config):
    return providers.get(config.provider)


def _bootstrap(repo: Path, config: Config, writes: dict[str, str | None]) -> None:
    prov = _prov(config)
    if has_provider(repo / config.paths.infra, prov.TF_PROVIDER):
        return
    rel = f"{config.paths.infra}/providers.tf"
    _check_free(repo, rel)
    writes[rel] = prov.render_providers(config.region)


# ---- planning -------------------------------------------------------------


def _requirements_file(repo: Path, config: Config, writes: dict[str, str | None]) -> str | None:
    """The .tf file holding the module's one `required_providers` block, if any."""
    infra = repo / config.paths.infra
    texts = {rel: text for rel, text in writes.items() if text is not None}
    for path in sorted(infra.glob("*.tf")) if infra.exists() else []:
        texts.setdefault(f"{config.paths.infra}/{path.name}", path.read_text())
    return next((rel for rel, text in sorted(texts.items())
                 if HclDocument(text).has_block(("terraform", "required_providers"))), None)


def _add_atlas_provider(repo: Path, config: Config, writes: dict[str, str | None]) -> None:
    atlas_rel = f"{config.paths.infra}/{atlas.PROVIDER_FILE}"
    _check_free(repo, atlas_rel)
    req = _requirements_file(repo, config, writes)
    if req is not None:
        text = writes.get(req) or (repo / req).read_text()
        writes[req] = atlas.require(HclDocument(text)).text
    writes[atlas_rel] = atlas.render_provider(with_requirement=req is None)


def _plan_add_database(e: AddDatabase, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_name(e.name)
    _check_choice("engine", e.engine, ENGINES)
    _check_choice("size", e.size, SIZES)
    _check_new(graph, f"{Kind.DATABASE}:{e.name}")
    prov = _prov(config)
    rel = f"{config.paths.infra}/{prov.database_file(e.name)}"
    _check_free(repo, rel)

    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_database(e.name, e.engine, e.size, config.region)
    if e.engine == "mongodb" and not has_provider(repo / config.paths.infra, "mongodbatlas"):
        _add_atlas_provider(repo, config, writes)

    expected = graph.copy()
    expected.add(Node.create(Kind.DATABASE, e.name, {"engine": e.engine, "size": e.size},
                             [SourceRef(rel, f"{prov.database_type(e.engine)}.{e.name}")]))
    return _Plan(writes, expected)


def _check_scaling(min_instances: int, max_instances: int) -> None:
    if min_instances < 0 or max_instances < 1 or min_instances > max_instances:
        raise EditError("INVALID_VALUE", f"instances min={min_instances} max={max_instances}: need 0 <= min <= max, max >= 1")


def _plan_add_service(e: AddService, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_name(e.name)
    _check_choice("framework", e.framework, skeletons.FRAMEWORKS)
    _check_choice("exposure", e.exposure, EXPOSURES)
    _check_scaling(e.min_instances, e.max_instances)
    if e.image is not None:
        _check_image(e.image)
    _check_new(graph, f"{Kind.SERVICE}:{e.name}")
    prov = _prov(config)
    image = e.image or prov.PLACEHOLDER_IMAGE
    rel = f"{config.paths.infra}/{prov.service_file(e.name)}"
    folder = f"{config.paths.services}/{e.name}"
    _check_free(repo, rel)
    _check_free(repo, folder)

    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_service(e.name, e.exposure, e.min_instances, e.max_instances, config.region, image)
    for sub, text in skeletons.render(e.framework, e.name).items():
        writes[f"{folder}/{sub}"] = text

    expected = graph.copy()
    expected.add(Node.create(
        Kind.SERVICE, e.name,
        {"framework": e.framework, "exposure": e.exposure,
         "min_instances": e.min_instances, "max_instances": e.max_instances,
         "ui": "none",  # skeletons serve JSON only
         "image": image},
        [SourceRef(rel, f"{prov.SERVICE}.{e.name}")],
    ))
    return _Plan(writes, expected, [f"{folder}: {e.framework} skeleton with GET /health"])


def _existing(graph: ConceptGraph, node_id: str) -> Node:
    try:
        return graph.get(node_id)
    except UnknownNode:
        raise EditError("UNKNOWN_NODE", f"{node_id} does not exist") from None


def _doc(repo: Path, node: Node) -> tuple[str, HclDocument]:
    rel = node.source_refs[0].path
    return rel, HclDocument((repo / rel).read_text())


class _Docs:
    """Edits spread over several files: each file is read once and patched in turn."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.docs: dict[str, HclDocument] = {}

    def get(self, rel: str) -> HclDocument:
        if rel not in self.docs:
            path = self.repo / rel
            self.docs[rel] = HclDocument(path.read_text() if path.exists() else "")
        return self.docs[rel]

    def set(self, rel: str, doc: HclDocument) -> None:
        self.docs[rel] = doc

    def writes(self) -> dict[str, str | None]:
        return {rel: d.text if d.text.strip() else None for rel, d in self.docs.items()}


def _find(repo: Path, config: Config, rtype: str, label: str) -> SourceRef | None:
    for r in read_dir(repo / config.paths.infra, repo):
        if (r.type, r.label) == (rtype, label):
            return SourceRef(r.path, r.address)
    return None


def _relation(graph: ConceptGraph, kind: RelationKind, source: str, target: str) -> Relation | None:
    return next((r for r in graph.relations_from(source) if r.kind == kind and r.target == target), None)


def _plan_link(e: Link, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_choice("access", e.access, ACCESS)
    svc = _app(graph, e.service)
    db = _existing(graph, f"{Kind.DATABASE}:{e.database}")
    rel, doc = _doc(repo, svc)
    linked = any(r.target == db.id for r in graph.relations_from(svc.id))
    doc = _prov(config).patch_link(doc, e.service, e.database, e.access, linked, db.props.get("engine", "postgres"))

    expected = graph.copy()
    expected.unlink(svc.id, db.id)
    expected.link(Relation(RelationKind.LINK, svc.id, db.id, {"access": e.access}))
    return _Plan({rel: doc.text}, expected)


def _plan_unlink(e: Unlink, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    svc = _app(graph, e.service)
    db = _existing(graph, f"{Kind.DATABASE}:{e.database}")
    if not any(r.target == db.id for r in graph.relations_from(svc.id)):
        raise EditError("NOT_LINKED", f"{svc.id} is not linked to {db.id}")
    rel, doc = _doc(repo, svc)
    doc = _prov(config).patch_unlink(doc, e.service, e.database)

    expected = graph.copy()
    expected.unlink(svc.id, db.id)
    return _Plan({rel: doc.text}, expected)


def _plan_set_stack(e: SetStack, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    node = _existing(graph, e.node_id)
    keys = set(e.props)
    if keys & _IMMUTABLE[node.kind]:
        raise EditError("IMMUTABLE", f"{', '.join(sorted(keys & _IMMUTABLE[node.kind]))} can't change after creation")
    if not _SETTABLE[node.kind]:
        raise EditError("INVALID_VALUE", f"a {node.kind} has no stack props to change")
    unknown = keys - _SETTABLE[node.kind]
    if unknown:
        raise EditError("INVALID_VALUE", f"unknown {node.kind} props: {', '.join(sorted(unknown))}")
    props = {**node.props, **e.props}
    prov = _prov(config)
    if node.kind in _FRONTS:
        docs = _Docs(repo)
        if node.kind is Kind.GATEWAY:
            if not isinstance(props["cdn"], bool):
                raise EditError("INVALID_VALUE", f"cdn={props['cdn']!r}: true or false")
            _rewrite_front(docs, config, graph, node, _gateway_state(graph, node, cdn=props["cdn"]))
        else:
            _check_api_settings(props["keys"], props["quota"])
            _rewrite_front(docs, config, graph, node, _api_state(graph, node, keys=props["keys"], quota=props["quota"]))
        expected = graph.copy()
        expected.replace(Node.create(node.kind, node.name, props, node.source_refs))
        return _Plan(docs.writes(), expected)
    rel, doc = _doc(repo, node)

    if node.kind is Kind.SERVICE:
        _check_choice("exposure", props["exposure"], EXPOSURES)
        _check_scaling(props["min_instances"], props["max_instances"])
        if "exposure" in e.props:
            doc = prov.patch_exposure(doc, node.name, props["exposure"], *_behind(graph, node.id))
        if "image" in e.props:
            _check_image(props["image"])
            doc = prov.patch_image(doc, node.name, props["image"])
        doc = prov.patch_scaling(doc, node.name, e.props.get("min_instances"), e.props.get("max_instances"))
    elif node.kind is Kind.WORKER:
        if int(props["instances"]) < 1:
            raise EditError("INVALID_VALUE", f"instances={props['instances']}: a worker runs at least 1")
        if "image" in e.props:
            _check_image(props["image"])
            doc = prov.patch_image(doc, node.name, props["image"])
        if "instances" in e.props:
            doc = prov.patch_instances(doc, node.name, props["instances"])
    elif node.kind is Kind.JOB:
        if "schedule" in e.props:
            _check_schedule(props["schedule"])
            doc = prov.patch_schedule(doc, node.name, props["schedule"], config.region)
        if "image" in e.props:
            _check_image(props["image"])
            doc = prov.patch_image(doc, node.name, props["image"])
    elif node.kind is Kind.CACHE:
        _check_choice("size", props["size"], SIZES)
        doc = prov.patch_cache_size(doc, node.name, props["size"])
    else:
        _check_choice("size", props["size"], SIZES)
        patch_size = atlas.patch_size if node.props.get("engine") == "mongodb" else prov.patch_size
        doc = patch_size(doc, node.name, props["size"])

    expected = graph.copy()
    expected.replace(Node.create(node.kind, node.name, props, node.source_refs))
    return _Plan({rel: doc.text}, expected)


def _drop_uses(docs: _Docs, prov, graph: ConceptGraph, use: Relation) -> None:
    svc = graph.get(use.source)
    rel = svc.source_refs[0].path
    docs.set(rel, prov.patch_drop(docs.get(rel), svc.name, list(use.props["env"])))


def _remove_secrets(docs: _Docs, prov, third_party: Node) -> None:
    for ref in third_party.source_refs:
        docs.set(ref.path, prov.remove_secret(docs.get(ref.path), ref.address.split(".", 1)[1]))


def _plan_remove(e: Remove, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    node = _existing(graph, e.node_id)
    prov = _prov(config)
    docs = _Docs(repo)
    notes: list[str] = []
    expected = graph.copy()

    if node.kind is Kind.THIRD_PARTY:
        for use in graph.relations_to(node.id):
            _drop_uses(docs, prov, graph, use)
        _remove_secrets(docs, prov, node)
        expected.remove(node.id)
        return _Plan(docs.writes(), expected, notes)

    users = graph.relations_to(node.id)
    if users:
        raise EditError("IN_USE", f"{node.id} is used by {', '.join(r.source for r in users)}; remove those links first")
    rel = node.source_refs[0].path
    if node.kind in _FRONTS:
        _rewrite_front(docs, config, graph, node, None)  # its routes go with it
        for route in graph.relations_from(node.id):
            _set_access(docs, prov, graph, route.target, without=node.id)
        _drop_companion(docs, repo, config, graph, node)
    elif node.kind is Kind.DOMAIN:
        for record in graph.relations_from(node.id):
            gw = graph.get(record.target)
            hosts = tuple(r.props["host"] for r in graph.relations_to(gw.id) if r.source != node.id)
            _rewrite_front(docs, config, graph, gw, _gateway_state(graph, gw, hosts=hosts))
            docs.set(rel, prov.remove_record(docs.get(rel), node.name, gw.name))
        docs.set(rel, prov.remove_domain(docs.get(rel), node.name))
    elif node.kind in APP_KINDS:
        for link in graph.relations_from(node.id):
            kind, target = link.target.split(":", 1)
            if kind == Kind.BUCKET:
                _drop_grants(docs, repo, config, node.name, target)
            elif kind == Kind.QUEUE:
                _drop_grants(docs, repo, config, node.name, target, _prov(config).queue_grants)
            elif kind == Kind.TOPIC:
                _drop_grants(docs, repo, config, node.name, target, _prov(config).topic_grants)
        remove = prov.remove_job if node.kind is Kind.JOB else prov.remove_service
        docs.set(rel, remove(docs.get(rel), node.name))
        if (repo / config.paths.services / node.name).exists():
            notes.append(f"{config.paths.services}/{node.name} kept: delete the code yourself if you don't need it")
        for use in graph.relations_from(node.id):
            if use.kind == RelationKind.USE and len(graph.relations_to(use.target)) == 1:
                expected.remove(use.target)  # nobody else uses it: it disappears with its last user
                notes.append(f"{use.target}: its vault secret is kept; remove it with the third party if unused")
    elif node.kind is Kind.CACHE:
        docs.set(rel, prov.remove_cache(docs.get(rel), node.name))
    elif node.kind is Kind.BUCKET:
        docs.set(rel, prov.remove_bucket(docs.get(rel), node.name))
    elif node.kind is Kind.QUEUE:
        docs.set(rel, prov.remove_queue(docs.get(rel), node.name))
    elif node.kind is Kind.TOPIC:
        docs.set(rel, prov.remove_topic(docs.get(rel), node.name))
    elif node.kind is Kind.STATIC_SITE:
        docs.set(rel, prov.remove_site(docs.get(rel), node.name))
        if (repo / config.paths.sites / node.name).exists():
            notes.append(f"{config.paths.sites}/{node.name} kept: delete the code yourself if you don't need it")
    else:
        engine = node.props.get("engine", "postgres")
        docs.set(rel, prov.remove_database(docs.get(rel), node.name, engine))
        mongos = [n for n in graph.nodes_at(1) if n.kind is Kind.DATABASE and n.props.get("engine") == "mongodb"]
        atlas_rel = f"{config.paths.infra}/{atlas.PROVIDER_FILE}"
        if engine == "mongodb" and len(mongos) == 1 and (repo / atlas_rel).exists():
            docs.set(atlas_rel, HclDocument(""))  # the last MongoDB is gone: so is the Atlas provider
            req = _requirements_file(repo, config, {atlas_rel: None})
            if req is not None and req != atlas_rel:
                docs.set(req, atlas.unrequire(docs.get(req)))
    expected.remove(node.id)
    return _Plan(docs.writes(), expected, notes)


def _plan_add_static_site(e: AddStaticSite, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_name(e.name)
    _check_choice("framework", e.framework, skeletons.SITE_FRAMEWORKS)
    _check_new(graph, f"{Kind.STATIC_SITE}:{e.name}")
    prov = _prov(config)
    rel = f"{config.paths.infra}/{prov.site_file(e.name)}"
    folder = f"{config.paths.sites}/{e.name}"
    _check_free(repo, rel)
    _check_free(repo, folder)

    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_site(e.name, config.region)
    for sub_path, text in skeletons.render_site(e.framework, e.name).items():
        writes[f"{folder}/{sub_path}"] = text

    expected = graph.copy()
    expected.add(Node.create(Kind.STATIC_SITE, e.name, {"framework": e.framework},
                             [SourceRef(rel, f"{prov.BUCKET}.{e.name}")]))
    return _Plan(writes, expected, [f"{folder}: {e.framework} app reading /config.json; "
                                    f"upload its build to the bucket"])


def _plan_call(e: Call, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    src, tgt = _existing(graph, e.source), _existing(graph, e.target)
    if src.kind not in (*APP_KINDS, Kind.STATIC_SITE) or tgt.kind is not Kind.SERVICE or src.id == tgt.id:
        raise EditError("INVALID_VALUE", f"{src.id} can't call {tgt.id}: only a service has a URL to call")
    if _relation(graph, RelationKind.CALL, src.id, tgt.id):
        raise EditError("ALREADY_EXISTS", f"{src.id} already calls {tgt.id}")
    rel, doc = _doc(repo, src)
    doc = _prov(config).patch_call(doc, str(src.kind), src.name, tgt.name)

    expected = graph.copy()
    expected.link(Relation(RelationKind.CALL, src.id, tgt.id, {"env": [url_env(tgt.name)]}))
    return _Plan({rel: doc.text}, expected)


def _plan_uncall(e: Uncall, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    src, tgt = _existing(graph, e.source), _existing(graph, e.target)
    if not _relation(graph, RelationKind.CALL, src.id, tgt.id):
        raise EditError("NOT_LINKED", f"{src.id} does not call {tgt.id}")
    rel, doc = _doc(repo, src)
    doc = _prov(config).patch_uncall(doc, str(src.kind), src.name, tgt.name)

    expected = graph.copy()
    expected.unlink(src.id, tgt.id)
    return _Plan({rel: doc.text}, expected)


def _plan_use(e: UseThirdParty, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_name(e.third_party)
    svc = _app(graph, e.service)
    tp_id = f"{Kind.THIRD_PARTY}:{e.third_party}"
    if _relation(graph, RelationKind.USE, svc.id, tp_id):
        raise EditError("ALREADY_EXISTS", f"{svc.id} already uses {tp_id}")
    prov = _prov(config)
    docs = _Docs(repo)
    label = secret_label(e.third_party)
    secret = _find(repo, config, prov.SECRET, label)
    if secret is None:
        rel = f"{config.paths.infra}/secrets.tf"
        docs.set(rel, docs.get(rel).append_block(prov.render_secret(e.third_party)))
        secret = SourceRef(rel, f"{prov.SECRET}.{label}")
    svc_rel = svc.source_refs[0].path
    docs.set(svc_rel, prov.patch_use(docs.get(svc_rel), svc.name, e.third_party))

    expected = graph.copy()
    try:
        old = expected.get(tp_id)
        refs = sorted(set(old.source_refs) | {secret}, key=lambda r: (r.path, r.address))
        expected.replace(Node.create(Kind.THIRD_PARTY, e.third_party, {}, refs))
    except UnknownNode:
        expected.add(Node.create(Kind.THIRD_PARTY, e.third_party, {}, [secret]))
    expected.link(Relation(RelationKind.USE, svc.id, tp_id, {"env": [secret_env(e.third_party)], "secret": True}))
    return _Plan(docs.writes(), expected, [f"put the {e.third_party} key in the vault secret {secret.address}"])


def _plan_drop(e: DropThirdParty, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    svc = _app(graph, e.service)
    tp_id = f"{Kind.THIRD_PARTY}:{e.third_party}"
    use = _relation(graph, RelationKind.USE, svc.id, tp_id)
    if use is None:
        raise EditError("NOT_LINKED", f"{svc.id} does not use {tp_id}")
    prov = _prov(config)
    docs = _Docs(repo)
    _drop_uses(docs, prov, graph, use)

    expected = graph.copy()
    expected.unlink(svc.id, tp_id)
    if len(graph.relations_to(tp_id)) == 1:  # it was the last user: the secret goes too
        _remove_secrets(docs, prov, graph.get(tp_id))
        expected.remove(tp_id)
    return _Plan(docs.writes(), expected)


def _plan_add_cache(e: AddCache, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_name(e.name)
    _check_choice("size", e.size, SIZES)
    _check_choice("engine", e.engine, ("redis",))
    _check_new(graph, f"{Kind.CACHE}:{e.name}")
    prov = _prov(config)
    rel = f"{config.paths.infra}/{prov.cache_file(e.name)}"
    _check_free(repo, rel)

    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_cache(e.name, e.size, config.region)

    expected = graph.copy()
    expected.add(Node.create(Kind.CACHE, e.name, {"engine": e.engine, "size": e.size},
                             [SourceRef(rel, f"{prov.CACHE}.{e.name}")]))
    return _Plan(writes, expected)


def _plan_link_cache(e: LinkCache, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    svc = _app(graph, e.service)
    cache = _existing(graph, f"{Kind.CACHE}:{e.cache}")
    if _relation(graph, RelationKind.LINK, svc.id, cache.id):
        raise EditError("ALREADY_EXISTS", f"{svc.id} already uses {cache.id}")
    rel, doc = _doc(repo, svc)
    doc = _prov(config).patch_link_cache(doc, svc.name, cache.name)

    expected = graph.copy()
    expected.link(Relation(RelationKind.LINK, svc.id, cache.id, {"env": [url_env(cache.name)]}))
    return _Plan({rel: doc.text}, expected)


def _plan_unlink_cache(e: UnlinkCache, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    svc = _app(graph, e.service)
    cache = _existing(graph, f"{Kind.CACHE}:{e.cache}")
    if not _relation(graph, RelationKind.LINK, svc.id, cache.id):
        raise EditError("NOT_LINKED", f"{svc.id} does not use {cache.id}")
    rel, doc = _doc(repo, svc)
    doc = _prov(config).patch_unlink_cache(doc, svc.name, cache.name)

    expected = graph.copy()
    expected.unlink(svc.id, cache.id)
    return _Plan({rel: doc.text}, expected)


# ---- buckets ----------------------------------------------------------------------

def _plan_add_bucket(e: AddBucket, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_name(e.name)
    _check_new(graph, f"{Kind.BUCKET}:{e.name}")
    _check_new(graph, f"{Kind.STATIC_SITE}:{e.name}")  # a static site is a bucket too: same resource name
    prov = _prov(config)
    rel = f"{config.paths.infra}/{prov.bucket_file(e.name)}"
    _check_free(repo, rel)

    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_bucket(e.name, config.region)

    expected = graph.copy()
    expected.add(Node.create(Kind.BUCKET, e.name, {}, [SourceRef(rel, f"{prov.BUCKET}.{e.name}")]))
    return _Plan(writes, expected)


def _drop_grants(docs: _Docs, repo: Path, config: Config, service: str, target: str, find=None) -> None:
    find = find or _prov(config).grants  # bucket grants by default
    for g in find(read_dir(repo / config.paths.infra, repo), service, target):
        docs.set(g.path, docs.get(g.path).remove_block(("resource", g.type, g.label)))


def _plan_link_bucket(e: LinkBucket, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_choice("access", e.access, ACCESS)
    svc = _app(graph, e.service)
    bucket = _existing(graph, f"{Kind.BUCKET}:{e.bucket}")
    prov = _prov(config)
    grant = prov.render_grant(read_dir(repo / config.paths.infra, repo), svc.name, bucket.name, e.access)
    if grant is None:
        raise EditError("UNSUPPORTED_LAYOUT", f"{svc.id} has no task role to grant bucket access to; add task_role_arn")
    docs = _Docs(repo)
    _drop_grants(docs, repo, config, svc.name, bucket.name)
    rel = svc.source_refs[0].path
    doc = docs.get(rel)
    if not _relation(graph, RelationKind.LINK, svc.id, bucket.id):
        doc = prov.patch_link_bucket(doc, svc.name, bucket.name)
    docs.set(rel, doc.append_block(grant))

    expected = graph.copy()
    expected.unlink(svc.id, bucket.id)
    expected.link(Relation(RelationKind.LINK, svc.id, bucket.id, {"access": e.access, "env": [bucket_env(bucket.name)]}))
    return _Plan(docs.writes(), expected)


def _plan_unlink_bucket(e: UnlinkBucket, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    svc = _app(graph, e.service)
    bucket = _existing(graph, f"{Kind.BUCKET}:{e.bucket}")
    if not _relation(graph, RelationKind.LINK, svc.id, bucket.id):
        raise EditError("NOT_LINKED", f"{svc.id} does not use {bucket.id}")
    docs = _Docs(repo)
    _drop_grants(docs, repo, config, svc.name, bucket.name)
    rel = svc.source_refs[0].path
    docs.set(rel, _prov(config).patch_unlink_bucket(docs.get(rel), svc.name, bucket.name))

    expected = graph.copy()
    expected.unlink(svc.id, bucket.id)
    return _Plan(docs.writes(), expected)


# ---- queues -------------------------------------------------------------------------

def _plan_add_queue(e: AddQueue, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_name(e.name)
    _check_new(graph, f"{Kind.QUEUE}:{e.name}")
    prov = _prov(config)
    rel = f"{config.paths.infra}/{prov.queue_file(e.name)}"
    _check_free(repo, rel)

    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_queue(e.name, config.region)

    expected = graph.copy()
    expected.add(Node.create(Kind.QUEUE, e.name, {}, [SourceRef(rel, f"{prov.QUEUE}.{e.name}")]))
    return _Plan(writes, expected)


def _plan_link_queue(e: LinkQueue, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_choice("mode", e.mode, QUEUE_MODES)
    svc = _app(graph, e.service)
    queue = _existing(graph, f"{Kind.QUEUE}:{e.queue}")
    prov = _prov(config)
    grant = prov.render_queue_grant(read_dir(repo / config.paths.infra, repo), svc.name, queue.name, e.mode)
    if grant is None:
        raise EditError("UNSUPPORTED_LAYOUT", f"{svc.id} has no task role to grant queue access to; add task_role_arn")
    docs = _Docs(repo)
    _drop_grants(docs, repo, config, svc.name, queue.name, prov.queue_grants)
    rel = svc.source_refs[0].path
    doc = docs.get(rel)
    if _relation(graph, RelationKind.LINK, svc.id, queue.id):
        doc = prov.patch_unlink_queue(doc, svc.name, queue.name)  # the env var may change with the mode
    doc = prov.patch_link_queue(doc, svc.name, queue.name, e.mode)
    docs.set(rel, doc.append_block(grant))

    expected = graph.copy()
    expected.unlink(svc.id, queue.id)
    expected.link(Relation(RelationKind.LINK, svc.id, queue.id,
                           {"mode": e.mode, "env": [prov.queue_env(queue.name, e.mode)]}))
    return _Plan(docs.writes(), expected)


def _plan_unlink_queue(e: UnlinkQueue, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    svc = _app(graph, e.service)
    queue = _existing(graph, f"{Kind.QUEUE}:{e.queue}")
    if not _relation(graph, RelationKind.LINK, svc.id, queue.id):
        raise EditError("NOT_LINKED", f"{svc.id} does not use {queue.id}")
    prov = _prov(config)
    docs = _Docs(repo)
    _drop_grants(docs, repo, config, svc.name, queue.name, prov.queue_grants)
    rel = svc.source_refs[0].path
    docs.set(rel, prov.patch_unlink_queue(docs.get(rel), svc.name, queue.name))

    expected = graph.copy()
    expected.unlink(svc.id, queue.id)
    return _Plan(docs.writes(), expected)


# ---- topics (fan-out) ---------------------------------------------------------------

def _plan_add_topic(e: AddTopic, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_name(e.name)
    _check_new(graph, f"{Kind.TOPIC}:{e.name}")
    prov = _prov(config)
    rel = f"{config.paths.infra}/{prov.topic_file(e.name)}"
    _check_free(repo, rel)

    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_topic(e.name, config.region)

    expected = graph.copy()
    expected.add(Node.create(Kind.TOPIC, e.name, {}, [SourceRef(rel, f"{prov.TOPIC}.{e.name}")]))
    return _Plan(writes, expected)


def _plan_link_topic(e: LinkTopic, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_choice("mode", e.mode, TOPIC_MODES)
    svc = _app(graph, e.service)
    topic = _existing(graph, f"{Kind.TOPIC}:{e.topic}")
    prov = _prov(config)
    resources = read_dir(repo / config.paths.infra, repo)
    blocks = prov.render_topic_link(resources, svc.name, topic.name, e.mode)
    if blocks is None:
        raise EditError("UNSUPPORTED_LAYOUT", f"{svc.id} has no task role to grant topic access to; add task_role_arn")
    if e.mode in _topic_modes(graph, svc.id, topic.id):
        raise EditError("ALREADY_LINKED", f"{svc.id} already does {e.mode} on {topic.id}")
    docs = _Docs(repo)
    rel = svc.source_refs[0].path
    doc = prov.patch_link_topic(docs.get(rel), svc.name, topic.name, e.mode)
    docs.set(rel, doc.append_block(blocks))

    expected = graph.copy()
    expected.link(Relation(RelationKind.LINK, svc.id, topic.id,
                           {"mode": e.mode, "env": [prov.topic_env(topic.name, e.mode)]}))
    return _Plan(docs.writes(), expected)


def _topic_modes(graph: ConceptGraph, app: str, topic: str) -> set[str]:
    return {str(r.props.get("mode")) for r in graph.relations_from(app) if r.kind == RelationKind.LINK and r.target == topic}


def _plan_unlink_topic(e: UnlinkTopic, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    svc = _app(graph, e.service)
    topic = _existing(graph, f"{Kind.TOPIC}:{e.topic}")
    if e.mode is not None:
        _check_choice("mode", e.mode, TOPIC_MODES)
    modes = _topic_modes(graph, svc.id, topic.id)
    if not modes or (e.mode is not None and e.mode not in modes):
        raise EditError("NOT_LINKED", f"{svc.id} does not {e.mode or 'use'} {topic.id}")
    prov = _prov(config)
    resources = read_dir(repo / config.paths.infra, repo)
    docs = _Docs(repo)
    for g in prov.topic_grants(resources, svc.name, topic.name, e.mode):
        docs.set(g.path, docs.get(g.path).remove_block(("resource", g.type, g.label)))
    rel = svc.source_refs[0].path
    docs.set(rel, prov.patch_unlink_topic(docs.get(rel), resources, svc.name, topic.name, e.mode))

    expected = graph.copy()
    expected.unlink(svc.id, topic.id)
    for r in graph.relations_from(svc.id):
        if r.kind == RelationKind.LINK and r.target == topic.id and e.mode is not None and r.props.get("mode") != e.mode:
            expected.link(r)
    return _Plan(docs.writes(), expected)


# ---- edge: gateways and domains ---------------------------------------------------------

_PATH = re.compile(r"^/([a-z0-9._~-]+(/[a-z0-9._~-]+)*)?$")  # "/" or "/a/b", lowercase, no trailing "/"
_LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
_SUBDOMAIN = re.compile(rf"^({_LABEL}(\.{_LABEL})*)?$")
_DNS_NAME = re.compile(rf"^{_LABEL}(\.{_LABEL})+$")
_ROUTABLE = (Kind.SERVICE, Kind.STATIC_SITE)  # what has a URL to send requests to


def _check_supported(config: Config, kind: Kind) -> None:
    if kind not in _prov(config).KINDS:
        raise EditError("UNSUPPORTED_PROVIDER", f"a {kind} isn't supported on {config.provider} yet")


def _gateway_state(graph: ConceptGraph, gw: Node, *, cdn: bool | None = None,
                   routes: dict[str, str] | None = None, hosts: tuple[str, ...] | None = None) -> GatewayState:
    """The gateway as the graph has it, with some parts replaced. routes: target id -> path."""
    if routes is None:
        routes = {r.target: r.props["path"] for r in graph.relations_from(gw.id) if r.kind == RelationKind.ROUTE}
    if hosts is None:
        hosts = tuple(r.props["host"] for r in graph.relations_to(gw.id) if r.kind == RelationKind.RECORD)
    return GatewayState(gw.name, gw.props["cdn"] if cdn is None else cdn,
                        tuple((path, *target.split(":", 1)) for target, path in routes.items()), hosts)


def _api_state(graph: ConceptGraph, api: Node, *, keys: bool | None = None, quota: int | None = None,
               routes: dict[str, str] | None = None) -> ApiGatewayState:
    """The API gateway as the graph has it, with some parts replaced. routes: target id -> path."""
    routes = _routes(graph, api) if routes is None else routes
    return ApiGatewayState(api.name, api.props["keys"] if keys is None else keys,
                           api.props["quota"] if quota is None else quota,
                           tuple((path, target.split(":", 1)[1]) for target, path in routes.items()))


def _render_front(prov, config: Config, state: GatewayState | ApiGatewayState) -> str:
    render = prov.render_api_gateway if isinstance(state, ApiGatewayState) else prov.render_gateway
    return render(state, config.region)


def _rewrite_front(docs: _Docs, config: Config, graph: ConceptGraph, node: Node,
                   state: GatewayState | ApiGatewayState | None) -> None:
    """Write a gateway's (or API gateway's) file whole from `state` (None: delete it), unless it was changed by hand."""
    prov = _prov(config)
    rel = node.source_refs[0].path
    current = _gateway_state(graph, node) if node.kind is Kind.GATEWAY else _api_state(graph, node)
    if docs.get(rel).text != _render_front(prov, config, current):
        raise EditError("UNSUPPORTED_LAYOUT", f"{rel} was changed by hand: Common Ground writes it whole, "
                        f"so change the {KIND_WORDS[node.kind]} in its code yourself")
    docs.set(rel, HclDocument(_render_front(prov, config, state) if state else ""))


KIND_WORDS = {Kind.GATEWAY: "gateway", Kind.API_GATEWAY: "API gateway"}


def _behind(graph: ConceptGraph, node_id: str, without: str | None = None,
            adding: str | None = None) -> tuple[bool, bool]:
    """Whether a gateway, and whether an API gateway, routes to the node (after the change)."""
    sources = {r.source for r in graph.relations_to(node_id) if r.kind == RelationKind.ROUTE} - {without}
    sources |= {adding} if adding else set()
    return (any(s.startswith(f"{Kind.GATEWAY}:") for s in sources),
            any(s.startswith(f"{Kind.API_GATEWAY}:") for s in sources))


def _set_access(docs: _Docs, prov, graph: ConceptGraph, node_id: str, without: str | None = None,
                adding: str | None = None) -> None:
    """A service behind a gateway must let it in, even when it is internal."""
    node = graph.get(node_id)
    if node.kind is not Kind.SERVICE:
        return
    rel = node.source_refs[0].path
    docs.set(rel, prov.patch_exposure(docs.get(rel), node.name, node.props["exposure"],
                                      *_behind(graph, node_id, without, adding)))


def _add_companion(repo: Path, config: Config, writes: dict[str, str | None], kind: Kind) -> None:
    """The extra Terraform provider a concept needs, with the first of them."""
    comp = _prov(config).companion(kind)
    rel = comp and f"{config.paths.infra}/{comp.file}"
    if comp is None or (repo / rel).exists() or rel in writes:
        return
    req = _requirements_file(repo, config, writes)
    if req is not None:
        writes[req] = comp.require(HclDocument(writes.get(req) or (repo / req).read_text())).text
    writes[rel] = comp.render(config.region, req is None)


def _drop_companion(docs: _Docs, repo: Path, config: Config, graph: ConceptGraph, node: Node) -> None:
    """... and gone with the last of them."""
    comp = _prov(config).companion(node.kind)
    if comp is None or any(n.kind is node.kind and n.id != node.id for n in graph.nodes_at(1)):
        return
    rel = f"{config.paths.infra}/{comp.file}"
    if not (repo / rel).exists():
        return
    docs.set(rel, HclDocument(""))
    req = _requirements_file(repo, config, {rel: None})
    if req is not None and req != rel:
        docs.set(req, comp.unrequire(docs.get(req)))


def _front(graph: ConceptGraph, name: str) -> Node:
    for kind in _FRONTS:
        if graph.has(f"{kind}:{name}"):
            return graph.get(f"{kind}:{name}")
    raise EditError("UNKNOWN_NODE", f"no gateway or API gateway named {name}")


def _check_api_settings(keys: object, quota: object) -> None:
    if not isinstance(keys, bool):
        raise EditError("INVALID_VALUE", f"keys={keys!r}: true or false")
    if not isinstance(quota, int) or isinstance(quota, bool) or quota < 0:
        raise EditError("INVALID_VALUE", f"quota={quota!r}: requests per minute for each key, 0 = no limit")
    if quota and not keys:
        raise EditError("INVALID_VALUE", "a quota counts the calls of each API key: turn keys on, or set quota to 0")


def _plan_add_gateway(e: AddGateway, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_supported(config, Kind.GATEWAY)
    _check_name(e.name)
    _check_new(graph, f"{Kind.GATEWAY}:{e.name}")
    prov = _prov(config)
    rel = f"{config.paths.infra}/{prov.gateway_file(e.name)}"
    _check_free(repo, rel)
    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_gateway(GatewayState(e.name, e.cdn), config.region)
    expected = graph.copy()
    expected.add(Node.create(Kind.GATEWAY, e.name, {"cdn": e.cdn}, [SourceRef(rel, f"{prov.GATEWAY}.{e.name}")]))
    return _Plan(writes, expected)


def _routes(graph: ConceptGraph, gw: Node) -> dict[str, str]:
    return {r.target: r.props["path"] for r in graph.relations_from(gw.id) if r.kind == RelationKind.ROUTE}


def _check_default_route(routes: dict[str, str]) -> None:
    if routes and "/" not in routes.values():
        raise EditError("DEFAULT_ROUTE_NEEDED", "a gateway sends every path not routed elsewhere to its \"/\" route: "
                        "route \"/\" first, and keep it while other routes exist")


def _plan_route(e: Route, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    front = _front(graph, e.gateway)
    _check_supported(config, front.kind)
    api = front.kind is Kind.API_GATEWAY
    if e.target.split(":", 1)[0] not in ((Kind.SERVICE,) if api else _ROUTABLE):
        raise EditError("INVALID_VALUE", f"{e.target}: " + ("an API gateway routes to services" if api
                                                           else "a gateway routes to services and static sites"))
    if not _PATH.match(e.path):
        raise EditError("INVALID_VALUE", f"path={e.path!r}: \"/\" or like \"/api\" (lowercase, no trailing /)")
    target = _existing(graph, e.target)
    routes = {t: p for t, p in _routes(graph, front).items() if t != target.id}
    if e.path in routes.values():
        raise EditError("ALREADY_EXISTS", f"{front.id} already routes {e.path} elsewhere")
    routes[target.id] = e.path
    if not api:
        _check_default_route(routes)
    docs = _Docs(repo)
    state = _api_state(graph, front, routes=routes) if api else _gateway_state(graph, front, routes=routes)
    _rewrite_front(docs, config, graph, front, state)
    _set_access(docs, _prov(config), graph, target.id, adding=front.id)
    expected = graph.copy()
    expected.unlink(front.id, target.id)
    expected.link(Relation(RelationKind.ROUTE, front.id, target.id, {"path": e.path}))
    return _Plan(docs.writes(), expected)


def _plan_unroute(e: Unroute, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    front = _front(graph, e.gateway)
    if not _relation(graph, RelationKind.ROUTE, front.id, e.target):
        raise EditError("NOT_LINKED", f"{front.id} does not route to {e.target}")
    routes = {t: p for t, p in _routes(graph, front).items() if t != e.target}
    api = front.kind is Kind.API_GATEWAY
    if not api:
        _check_default_route(routes)
    docs = _Docs(repo)
    state = _api_state(graph, front, routes=routes) if api else _gateway_state(graph, front, routes=routes)
    _rewrite_front(docs, config, graph, front, state)
    _set_access(docs, _prov(config), graph, e.target, without=front.id)
    expected = graph.copy()
    expected.unlink(front.id, e.target)
    return _Plan(docs.writes(), expected)


def _plan_add_api_gateway(e: AddApiGateway, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_supported(config, Kind.API_GATEWAY)
    _check_name(e.name)
    _check_new(graph, f"{Kind.API_GATEWAY}:{e.name}")
    _check_api_settings(e.keys, e.quota)
    prov = _prov(config)
    rel = f"{config.paths.infra}/{prov.api_gateway_file(e.name)}"
    _check_free(repo, rel)
    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    _add_companion(repo, config, writes, Kind.API_GATEWAY)
    writes[rel] = prov.render_api_gateway(ApiGatewayState(e.name, e.keys, e.quota), config.region)
    expected = graph.copy()
    expected.add(Node.create(Kind.API_GATEWAY, e.name, {"keys": e.keys, "quota": e.quota},
                             [SourceRef(rel, f"{prov.API_GATEWAY}.{e.name}")]))
    return _Plan(writes, expected)


def _plan_add_domain(e: AddDomain, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_supported(config, Kind.DOMAIN)
    _check_name(e.name)
    if not _DNS_NAME.match(e.dns_name):
        raise EditError("INVALID_VALUE", f"dns_name={e.dns_name!r}: a lowercase domain like example.com")
    _check_new(graph, f"{Kind.DOMAIN}:{e.name}")
    prov = _prov(config)
    rel = f"{config.paths.infra}/{prov.domain_file(e.name)}"
    _check_free(repo, rel)
    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_domain(e.name, e.dns_name)
    expected = graph.copy()
    expected.add(Node.create(Kind.DOMAIN, e.name, {"dns_name": e.dns_name}, [SourceRef(rel, f"{prov.DOMAIN}.{e.name}")]))
    return _Plan(writes, expected)


def _plan_point_domain(e: PointDomain, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_supported(config, Kind.DOMAIN)
    if not _SUBDOMAIN.match(e.subdomain):
        raise EditError("INVALID_VALUE", f"subdomain={e.subdomain!r}: like www or api.eu, or empty for the domain itself")
    domain = _existing(graph, f"{Kind.DOMAIN}:{e.domain}")
    gw = _existing(graph, f"{Kind.GATEWAY}:{e.gateway}")
    dns_name = domain.props["dns_name"]
    host = f"{e.subdomain}.{dns_name}" if e.subdomain else dns_name
    prov = _prov(config)
    docs = _Docs(repo)
    hosts = tuple(r.props["host"] for r in graph.relations_to(gw.id) if r.kind == RelationKind.RECORD and r.source != domain.id)
    _rewrite_front(docs, config, graph, gw, _gateway_state(graph, gw, hosts=(*hosts, host)))
    rel = domain.source_refs[0].path
    doc = prov.remove_record(docs.get(rel), domain.name, gw.name)
    docs.set(rel, doc.append_block(prov.render_record(domain.name, gw.name, host)))
    expected = graph.copy()
    expected.unlink(domain.id, gw.id)
    expected.link(Relation(RelationKind.RECORD, domain.id, gw.id, {"host": host}))
    return _Plan(docs.writes(), expected)


def _plan_unpoint_domain(e: UnpointDomain, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    domain = _existing(graph, f"{Kind.DOMAIN}:{e.domain}")
    gw = _existing(graph, f"{Kind.GATEWAY}:{e.gateway}")
    if not _relation(graph, RelationKind.RECORD, domain.id, gw.id):
        raise EditError("NOT_LINKED", f"no name in {domain.id} points at {gw.id}")
    prov = _prov(config)
    docs = _Docs(repo)
    hosts = tuple(r.props["host"] for r in graph.relations_to(gw.id) if r.kind == RelationKind.RECORD and r.source != domain.id)
    _rewrite_front(docs, config, graph, gw, _gateway_state(graph, gw, hosts=hosts))
    rel = domain.source_refs[0].path
    docs.set(rel, prov.remove_record(docs.get(rel), domain.name, gw.name))
    expected = graph.copy()
    expected.unlink(domain.id, gw.id)
    return _Plan(docs.writes(), expected)


# ---- workers ------------------------------------------------------------------------

def _plan_add_worker(e: AddWorker, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_name(e.name)
    if e.instances < 1:
        raise EditError("INVALID_VALUE", f"instances={e.instances}: a worker runs at least 1")
    if e.image is not None:
        _check_image(e.image)
    _check_new(graph, f"{Kind.WORKER}:{e.name}")
    prov = _prov(config)
    image = e.image or prov.PLACEHOLDER_IMAGE
    rel = f"{config.paths.infra}/{prov.service_file(e.name)}"
    folder = f"{config.paths.services}/{e.name}"
    _check_free(repo, rel)
    _check_free(repo, folder)

    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_worker(e.name, e.instances, config.region, image)
    for sub, text in skeletons.worker(e.name).items():
        writes[f"{folder}/{sub}"] = text

    expected = graph.copy()
    expected.add(Node.create(Kind.WORKER, e.name, {"instances": e.instances, "image": image},
                             [SourceRef(rel, f"{prov.WORKER}.{e.name}")]))
    return _Plan(writes, expected, [f"{folder}: a Python worker loop (worker.py)"])


def _plan_add_job(e: AddJob, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_name(e.name)
    _check_schedule(e.schedule)
    if e.image is not None:
        _check_image(e.image)
    _check_new(graph, f"{Kind.JOB}:{e.name}")
    prov = _prov(config)
    image = e.image or prov.PLACEHOLDER_IMAGE
    rel = f"{config.paths.infra}/{prov.service_file(e.name)}"
    folder = f"{config.paths.services}/{e.name}"
    _check_free(repo, rel)
    _check_free(repo, folder)

    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_job(e.name, e.schedule, config.region, image)
    for sub, text in skeletons.job(e.name).items():
        writes[f"{folder}/{sub}"] = text

    expected = graph.copy()
    expected.add(Node.create(Kind.JOB, e.name, {"schedule": e.schedule, "image": image},
                             [SourceRef(rel, f"{prov.JOB}.{e.name}")]))
    return _Plan(writes, expected, [f"{folder}: a Python script that runs once and exits (job.py)"])


_PLANNERS = {
    SetStack: _plan_set_stack,
    Remove: _plan_remove,
    AddDatabase: _plan_add_database,
    AddService: _plan_add_service,
    Link: _plan_link,
    Unlink: _plan_unlink,
    AddStaticSite: _plan_add_static_site,
    Call: _plan_call,
    Uncall: _plan_uncall,
    UseThirdParty: _plan_use,
    DropThirdParty: _plan_drop,
    AddCache: _plan_add_cache,
    LinkCache: _plan_link_cache,
    UnlinkCache: _plan_unlink_cache,
    AddBucket: _plan_add_bucket,
    LinkBucket: _plan_link_bucket,
    UnlinkBucket: _plan_unlink_bucket,
    AddQueue: _plan_add_queue,
    LinkQueue: _plan_link_queue,
    UnlinkQueue: _plan_unlink_queue,
    AddTopic: _plan_add_topic,
    AddGateway: _plan_add_gateway,
    Route: _plan_route,
    Unroute: _plan_unroute,
    AddDomain: _plan_add_domain,
    PointDomain: _plan_point_domain,
    UnpointDomain: _plan_unpoint_domain,
    AddApiGateway: _plan_add_api_gateway,
    LinkTopic: _plan_link_topic,
    UnlinkTopic: _plan_unlink_topic,
    AddWorker: _plan_add_worker,
    AddJob: _plan_add_job,
}


# ---- applying -------------------------------------------------------------


def _write_all(repo: Path, writes: dict[str, str | None]) -> tuple[dict[str, bytes | None], list[Path]]:
    """Write files; return what's needed to undo: old contents and created dirs."""
    originals: dict[str, bytes | None] = {}
    created_dirs: list[Path] = []
    for rel, text in writes.items():
        path = repo / rel
        originals[rel] = path.read_bytes() if path.exists() else None
        for parent in reversed(path.parents):
            if parent.is_relative_to(repo) and not parent.exists():
                parent.mkdir()
                created_dirs.append(parent)
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(text)
    return originals, created_dirs


def _rollback(repo: Path, originals: dict[str, bytes | None], created_dirs: list[Path]) -> None:
    for rel, data in originals.items():
        path = repo / rel
        if data is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(data)
    for d in reversed(created_dirs):
        if d.exists() and not any(d.iterdir()):
            d.rmdir()


def apply(repo: Path, edit: Edit) -> EditResult:
    config = load(repo)
    try:
        graph = extract(repo)
    except ExtractError as e:
        raise EditError(e.code, str(e)) from None

    try:
        plan = _PLANNERS[type(edit)](edit, graph, repo, config)
    except PatchError as e:
        raise EditError("UNSUPPORTED_LAYOUT", f"can't find where to edit: {e}. "
                        "The code is laid out differently from what Common Ground writes.") from None
    originals, created_dirs = _write_all(repo, plan.writes)
    try:
        actual = extract(repo)
    except ExtractError as e:
        _rollback(repo, originals, created_dirs)
        raise EditError("ROUND_TRIP_MISMATCH", f"generated code does not parse: {e}") from None
    if actual != plan.expected:
        _rollback(repo, originals, created_dirs)
        raise EditError("ROUND_TRIP_MISMATCH", "generated code does not read back as the requested change")

    return EditResult(
        created=sorted(r for r, old in originals.items() if old is None and plan.writes[r] is not None),
        changed=sorted(r for r, old in originals.items() if old is not None and plan.writes[r] is not None),
        deleted=sorted(r for r, old in originals.items() if plan.writes[r] is None),
        notes=plan.notes,
    )
