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
from common_ground import skeletons
from common_ground.hcl_patch import HclDocument, PatchError
from common_ground.terraform import has_provider

NAME = re.compile(r"^[a-z][a-z0-9-]{0,48}$")
RESERVED = {"providers"}
ENGINES = ("postgres", "mysql")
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
    size: str


@dataclass(frozen=True)
class AddService:
    name: str
    framework: str
    exposure: str = "internal"
    min_instances: int = 0
    max_instances: int = 3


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


Edit = AddDatabase | AddService | Link | Unlink | SetStack | Remove

# Changing these would mean rewriting app code or migrating data: not an infra edit.
_IMMUTABLE = {Kind.SERVICE: {"framework"}, Kind.DATABASE: {"engine"}}
_SETTABLE = {Kind.SERVICE: {"exposure", "min_instances", "max_instances"}, Kind.DATABASE: {"size"}}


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


def _check_new(graph: ConceptGraph, node_id: str) -> None:
    try:
        graph.get(node_id)
    except UnknownNode:
        return
    raise EditError("ALREADY_EXISTS", f"{node_id} already exists")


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

    expected = graph.copy()
    expected.add(Node.create(Kind.DATABASE, e.name, {"engine": e.engine, "size": e.size},
                             [SourceRef(rel, f"{prov.DATABASE}.{e.name}")]))
    return _Plan(writes, expected)


def _check_scaling(min_instances: int, max_instances: int) -> None:
    if min_instances < 0 or max_instances < 1 or min_instances > max_instances:
        raise EditError("INVALID_VALUE", f"instances min={min_instances} max={max_instances}: need 0 <= min <= max, max >= 1")


def _plan_add_service(e: AddService, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_name(e.name)
    _check_choice("framework", e.framework, skeletons.FRAMEWORKS)
    _check_choice("exposure", e.exposure, EXPOSURES)
    _check_scaling(e.min_instances, e.max_instances)
    _check_new(graph, f"{Kind.SERVICE}:{e.name}")
    prov = _prov(config)
    rel = f"{config.paths.infra}/{prov.service_file(e.name)}"
    folder = f"{config.paths.services}/{e.name}"
    _check_free(repo, rel)
    _check_free(repo, folder)

    writes: dict[str, str | None] = {}
    _bootstrap(repo, config, writes)
    writes[rel] = prov.render_service(e.name, e.exposure, e.min_instances, e.max_instances, config.region)
    for sub, text in skeletons.render(e.framework, e.name).items():
        writes[f"{folder}/{sub}"] = text

    expected = graph.copy()
    expected.add(Node.create(
        Kind.SERVICE, e.name,
        {"framework": e.framework, "exposure": e.exposure,
         "min_instances": e.min_instances, "max_instances": e.max_instances,
         "ui": "none"},  # skeletons serve JSON only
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


def _plan_link(e: Link, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    _check_choice("access", e.access, ACCESS)
    svc = _existing(graph, f"{Kind.SERVICE}:{e.service}")
    db = _existing(graph, f"{Kind.DATABASE}:{e.database}")
    rel, doc = _doc(repo, svc)
    linked = any(r.target == db.id for r in graph.relations_from(svc.id))
    doc = _prov(config).patch_link(doc, e.service, e.database, e.access, linked)

    expected = graph.copy()
    expected.unlink(svc.id, db.id)
    expected.link(Relation(RelationKind.LINK, svc.id, db.id, {"access": e.access}))
    return _Plan({rel: doc.text}, expected)


def _plan_unlink(e: Unlink, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    svc = _existing(graph, f"{Kind.SERVICE}:{e.service}")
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
    unknown = keys - _SETTABLE[node.kind]
    if unknown:
        raise EditError("INVALID_VALUE", f"unknown {node.kind} props: {', '.join(sorted(unknown))}")
    props = {**node.props, **e.props}
    prov = _prov(config)
    rel, doc = _doc(repo, node)

    if node.kind is Kind.SERVICE:
        _check_choice("exposure", props["exposure"], EXPOSURES)
        _check_scaling(props["min_instances"], props["max_instances"])
        if "exposure" in e.props:
            doc = prov.patch_exposure(doc, node.name, props["exposure"])
        doc = prov.patch_scaling(doc, node.name, e.props.get("min_instances"), e.props.get("max_instances"))
    else:
        _check_choice("size", props["size"], SIZES)
        doc = prov.patch_size(doc, node.name, props["size"])

    expected = graph.copy()
    expected.replace(Node.create(node.kind, node.name, props, node.source_refs))
    return _Plan({rel: doc.text}, expected)


def _plan_remove(e: Remove, graph: ConceptGraph, repo: Path, config: Config) -> _Plan:
    node = _existing(graph, e.node_id)
    users = graph.relations_to(node.id)
    if users:
        raise EditError("IN_USE", f"{node.id} is linked from {', '.join(r.source for r in users)}; unlink first")
    prov = _prov(config)
    rel, doc = _doc(repo, node)
    doc = prov.remove_service(doc, node.name) if node.kind is Kind.SERVICE else prov.remove_database(doc, node.name)
    notes = []
    if node.kind is Kind.SERVICE and (repo / config.paths.services / node.name).exists():
        notes.append(f"{config.paths.services}/{node.name} kept: delete the code yourself if you don't need it")

    expected = graph.copy()
    expected.remove(node.id)
    return _Plan({rel: doc.text if doc.text.strip() else None}, expected, notes)


_PLANNERS = {
    SetStack: _plan_set_stack,
    Remove: _plan_remove,
    AddDatabase: _plan_add_database,
    AddService: _plan_add_service,
    Link: _plan_link,
    Unlink: _plan_unlink,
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
