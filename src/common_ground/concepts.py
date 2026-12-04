"""Language-agnostic concept graph.

Nodes are concepts (Service, Database, ...), never code text. Each node keeps
`source_refs` pointing at the code it was read from, because the code is the
source of truth and edits must land back there.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Iterable, Mapping


class Kind(StrEnum):
    SERVICE = "service"
    DATABASE = "database"
    STATIC_SITE = "static_site"  # client-side app: static files in a bucket
    THIRD_PARTY = "third_party"  # outside service we call but don't run (Stripe, ...)
    CACHE = "cache"  # in-memory key-value store (Redis)
    BUCKET = "bucket"  # private object storage: files, uploads
    WORKER = "worker"  # long-running app with no URL: consumes a queue
    QUEUE = "queue"  # messages, each handled by one consumer (Pub/Sub, SQS)
    JOB = "job"  # app that runs to completion, on demand or on a schedule (cron)
    TOPIC = "topic"  # messages, each copied to every subscriber (fan-out: Pub/Sub, SNS)
    GATEWAY = "gateway"  # one public address in front of apps and sites: routes paths, may cache (CDN)
    DOMAIN = "domain"  # a DNS zone (example.com): its names point at gateways
    API_GATEWAY = "api_gateway"  # the public face of APIs: API keys, quotas; routes paths to services


_LEVEL: dict[Kind, int] = {
    Kind.SERVICE: 1,
    Kind.DATABASE: 1,
    Kind.STATIC_SITE: 1,
    Kind.THIRD_PARTY: 1,
    Kind.CACHE: 1,
    Kind.BUCKET: 1,
    Kind.QUEUE: 1,
    Kind.WORKER: 1,
    Kind.JOB: 1,
    Kind.TOPIC: 1,
    Kind.GATEWAY: 1,
    Kind.DOMAIN: 1,
    Kind.API_GATEWAY: 1,
}


class RelationKind(StrEnum):
    LINK = "link"  # service -> database (props: access) or -> cache (props: env)
    CALL = "call"  # service or static site -> service, props: env (the vars holding its URL)
    USE = "use"  # service -> third party, props: env, secret (any of them from the vault)
    ROUTE = "route"  # gateway (or API gateway) -> service or static site, props: path ("/" = everything not routed elsewhere)
    RECORD = "record"  # domain -> gateway, props: host (the name that points at it)


class UnknownNode(KeyError):
    pass


class DuplicateNode(ValueError):
    pass


@dataclass(frozen=True)
class SourceRef:
    path: str
    address: str


def _freeze(props: Mapping[str, Any] | None) -> Mapping[str, Any]:
    return MappingProxyType(dict(props or {}))


@dataclass(frozen=True)
class Node:
    id: str
    kind: Kind
    name: str
    props: Mapping[str, Any] = field(default_factory=lambda: _freeze(None))
    source_refs: tuple[SourceRef, ...] = ()

    @classmethod
    def create(
        cls,
        kind: Kind,
        name: str,
        props: Mapping[str, Any] | None = None,
        source_refs: Iterable[SourceRef] = (),
    ) -> Node:
        return cls(f"{kind}:{name}", kind, name, _freeze(props), tuple(source_refs))

    @property
    def level(self) -> int:
        return _LEVEL[self.kind]

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Node):
            return NotImplemented
        return (self.id, self.kind, self.name, dict(self.props), self.source_refs) == (
            other.id,
            other.kind,
            other.name,
            dict(other.props),
            other.source_refs,
        )

    def __hash__(self) -> int:
        return hash(self.id)


@dataclass(frozen=True)
class Relation:
    kind: RelationKind
    source: str
    target: str
    props: Mapping[str, Any] = field(default_factory=dict)

    def _key(self) -> tuple:
        return (self.kind, self.source, self.target, sorted(dict(self.props).items()))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Relation):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self) -> int:
        return hash((self.kind, self.source, self.target))


class ConceptGraph:
    def __init__(self) -> None:
        self._nodes: dict[str, Node] = {}
        self._relations: list[Relation] = []

    def add(self, node: Node) -> None:
        if node.id in self._nodes:
            raise DuplicateNode(node.id)
        self._nodes[node.id] = node

    def get(self, node_id: str) -> Node:
        try:
            return self._nodes[node_id]
        except KeyError:
            raise UnknownNode(node_id) from None

    def has(self, node_id: str) -> bool:
        return node_id in self._nodes

    def nodes_at(self, level: int) -> list[Node]:
        return sorted((n for n in self._nodes.values() if n.level == level), key=lambda n: n.id)

    def link(self, relation: Relation) -> None:
        self.get(relation.source)
        self.get(relation.target)
        self._relations.append(relation)

    def relations_from(self, node_id: str) -> list[Relation]:
        return sorted(
            (r for r in self._relations if r.source == node_id),
            key=lambda r: (r.kind, r.target),
        )

    def relations_to(self, node_id: str) -> list[Relation]:
        return sorted((r for r in self._relations if r.target == node_id), key=lambda r: (r.kind, r.source))

    def copy(self) -> ConceptGraph:
        c = ConceptGraph()
        c._nodes = dict(self._nodes)
        c._relations = list(self._relations)
        return c

    def replace(self, node: Node) -> None:
        self.get(node.id)
        self._nodes[node.id] = node

    def remove(self, node_id: str) -> None:
        self.get(node_id)
        del self._nodes[node_id]
        self._relations = [r for r in self._relations if node_id not in (r.source, r.target)]

    def unlink(self, source: str, target: str) -> None:
        self._relations = [r for r in self._relations if (r.source, r.target) != (source, target)]

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ConceptGraph):
            return NotImplemented
        return self._nodes == other._nodes and sorted(
            self._relations, key=Relation._key
        ) == sorted(other._relations, key=Relation._key)

    __hash__ = None  # type: ignore[assignment]
