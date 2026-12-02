import pytest

from common_ground.concepts import (
    ConceptGraph,
    DuplicateNode,
    Kind,
    Node,
    Relation,
    RelationKind,
    SourceRef,
    UnknownNode,
)


def service(name: str, **props) -> Node:
    return Node.create(Kind.SERVICE, name, props=props)


def database(name: str, **props) -> Node:
    return Node.create(Kind.DATABASE, name, props=props)


class TestNodeIdentity:
    def test_id_is_derived_from_kind_and_name(self):
        assert service("orders").id == "service:orders"
        assert database("main").id == "database:main"

    def test_same_kind_and_name_give_same_id_whatever_the_props(self):
        assert service("orders", framework="fastapi").id == service("orders", framework="django").id

    def test_level_comes_from_kind(self):
        assert service("orders").level == 1
        assert database("main").level == 1
        assert Node.create(Kind.STATIC_SITE, "web").level == 1
        assert Node.create(Kind.THIRD_PARTY, "stripe").level == 1
        assert Node.create(Kind.CACHE, "sessions").level == 1

    def test_new_kinds_have_readable_ids(self):
        assert Node.create(Kind.STATIC_SITE, "web").id == "static_site:web"
        assert Node.create(Kind.THIRD_PARTY, "stripe").id == "third_party:stripe"

    def test_source_refs_point_to_the_code_behind(self):
        ref = SourceRef(path="infra/orders.tf", address="google_cloud_run_v2_service.orders")
        node = Node.create(Kind.SERVICE, "orders", source_refs=[ref])
        assert node.source_refs == (ref,)

    def test_nodes_are_immutable(self):
        node = service("orders")
        with pytest.raises(AttributeError):
            node.name = "billing"  # type: ignore[misc]


class TestGraph:
    def test_add_and_get_node(self):
        graph = ConceptGraph()
        node = service("orders")
        graph.add(node)
        assert graph.get("service:orders") == node

    def test_duplicate_node_is_rejected(self):
        graph = ConceptGraph()
        graph.add(service("orders"))
        with pytest.raises(DuplicateNode):
            graph.add(service("orders", framework="django"))

    def test_get_unknown_node_raises(self):
        with pytest.raises(UnknownNode):
            ConceptGraph().get("service:nope")

    def test_nodes_at_level_are_sorted_by_id(self):
        graph = ConceptGraph()
        graph.add(service("orders"))
        graph.add(database("main"))
        graph.add(service("billing"))
        assert [n.id for n in graph.nodes_at(1)] == [
            "database:main",
            "service:billing",
            "service:orders",
        ]
        assert graph.nodes_at(3) == []

    def test_link_service_to_database(self):
        graph = ConceptGraph()
        graph.add(service("orders"))
        graph.add(database("main"))
        graph.link(Relation(RelationKind.LINK, "service:orders", "database:main", {"access": "rw"}))
        assert graph.relations_from("service:orders") == [
            Relation(RelationKind.LINK, "service:orders", "database:main", {"access": "rw"})
        ]
        assert graph.relations_from("database:main") == []

    def test_link_to_unknown_node_is_rejected(self):
        graph = ConceptGraph()
        graph.add(service("orders"))
        with pytest.raises(UnknownNode):
            graph.link(Relation(RelationKind.LINK, "service:orders", "database:ghost"))

    def test_graphs_built_in_any_order_are_equal(self):
        # Extraction order depends on file order; the graph must not.
        a = ConceptGraph()
        a.add(service("orders"))
        a.add(database("main"))
        a.link(Relation(RelationKind.LINK, "service:orders", "database:main"))

        b = ConceptGraph()
        b.add(database("main"))
        b.add(service("orders"))
        b.link(Relation(RelationKind.LINK, "service:orders", "database:main"))

        assert a == b

    def test_graphs_with_different_props_are_not_equal(self):
        a = ConceptGraph()
        a.add(service("orders", framework="fastapi"))
        b = ConceptGraph()
        b.add(service("orders", framework="django"))
        assert a != b


class TestGraphUpdates:
    def graph(self) -> ConceptGraph:
        g = ConceptGraph()
        g.add(service("orders", exposure="public"))
        g.add(database("main"))
        g.link(Relation(RelationKind.LINK, "service:orders", "database:main", {"access": "rw"}))
        return g

    def test_copy_is_independent(self):
        g = self.graph()
        c = g.copy()
        c.add(service("billing"))
        assert c != g
        assert g.copy() == g

    def test_replace_node_keeps_relations(self):
        g = self.graph()
        g.replace(service("orders", exposure="internal"))
        assert g.get("service:orders").props["exposure"] == "internal"
        assert len(g.relations_from("service:orders")) == 1

    def test_replace_unknown_raises(self):
        with pytest.raises(UnknownNode):
            self.graph().replace(service("nope"))

    def test_remove_node_drops_its_relations(self):
        g = self.graph()
        g.remove("database:main")
        assert g.relations_from("service:orders") == []
        with pytest.raises(UnknownNode):
            g.get("database:main")

    def test_unlink(self):
        g = self.graph()
        g.unlink("service:orders", "database:main")
        assert g.relations_from("service:orders") == []

    def test_relations_to(self):
        g = self.graph()
        assert [r.source for r in g.relations_to("database:main")] == ["service:orders"]
