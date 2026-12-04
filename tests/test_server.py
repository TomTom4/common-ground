from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from common_ground.concepts import ConceptGraph, Kind, Node, Relation, RelationKind, SourceRef
from common_ground.config import CONFIG_FILE
from common_ground.server import create_app


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / CONFIG_FILE).write_text('provider = "gcp"\nregion = "europe-west1"\n')
    return tmp_path


@pytest.fixture
def static(tmp_path: Path) -> Path:
    d = tmp_path / "static"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<!doctype html><title>Common Ground</title>")
    (d / "assets" / "app.js").write_text("console.log('hi')")
    return d


def client(repo: Path, static: Path, read_graph=None) -> TestClient:
    kwargs = {"read_graph": read_graph} if read_graph else {}
    return TestClient(create_app(repo, static_dir=static, **kwargs))


class TestApi:
    def test_empty_repo_gives_empty_level_1_graph(self, repo, static):
        r = client(repo, static).get("/api/graph")
        assert r.status_code == 200
        assert r.json() == {"level": 1, "nodes": [], "relations": []}

    def test_graph_json_shape(self, repo, static):
        def read(_repo: Path) -> ConceptGraph:
            g = ConceptGraph()
            g.add(Node.create(Kind.SERVICE, "orders", {"framework": "fastapi"},
                              [SourceRef("infra/orders.tf", "google_cloud_run_v2_service.orders")]))
            g.add(Node.create(Kind.DATABASE, "main", {"engine": "postgres"}))
            g.link(Relation(RelationKind.LINK, "service:orders", "database:main", {"access": "rw"}))
            return g

        body = client(repo, static, read).get("/api/graph").json()
        assert body["nodes"] == [
            {"id": "database:main", "kind": "database", "name": "main",
             "props": {"engine": "postgres"}, "source_refs": []},
            {"id": "service:orders", "kind": "service", "name": "orders",
             "props": {"framework": "fastapi"},
             "source_refs": [{"path": "infra/orders.tf",
                              "address": "google_cloud_run_v2_service.orders"}]},
        ]
        assert body["relations"] == [
            {"kind": "link", "source": "service:orders", "target": "database:main",
             "props": {"access": "rw"}},
        ]

    def test_config_endpoint(self, repo, static):
        r = client(repo, static).get("/api/config")
        body = r.json()
        kinds = body.pop("kinds")
        assert body == {"repo": repo.name, "provider": "gcp", "region": "europe-west1",
                        "placeholder_image": "us-docker.pkg.dev/cloudrun/container/hello"}
        assert {"service", "gateway", "domain"} <= set(kinds)  # the concepts this cloud supports

    def test_config_lists_only_what_the_cloud_supports(self, tmp_path, static):
        (tmp_path / "common-ground.toml").write_text('provider = "aws"\n')
        kinds = client(tmp_path, static).get("/api/config").json()["kinds"]
        assert "service" in kinds and "gateway" not in kinds and "domain" not in kinds

    def test_unknown_api_route_is_404_not_index(self, repo, static):
        assert client(repo, static).get("/api/nope").status_code == 404


class TestStatic:
    def test_root_serves_index(self, repo, static):
        r = client(repo, static).get("/")
        assert r.status_code == 200
        assert "<title>Common Ground</title>" in r.text

    def test_assets_have_content_type(self, repo, static):
        r = client(repo, static).get("/assets/app.js")
        assert r.status_code == 200
        assert "javascript" in r.headers["content-type"]

    def test_unknown_page_falls_back_to_index(self, repo, static):
        # client-side routes like /level/2/service:orders
        r = client(repo, static).get("/level/2/service:orders")
        assert r.status_code == 200
        assert "<title>Common Ground</title>" in r.text

    def test_missing_build_gives_typed_error(self, repo, tmp_path):
        r = client(repo, tmp_path / "nope").get("/")
        assert r.status_code == 503
        assert r.json()["error"] == "UI_NOT_BUILT"


class TestRealExtraction:
    def test_default_reader_is_the_terraform_extractor(self, static):
        fixture = Path(__file__).parent / "fixtures" / "gcp_basic"
        body = TestClient(create_app(fixture, static_dir=static)).get("/api/graph").json()
        assert [n["id"] for n in body["nodes"]] == [
            "bucket:assets", "cache:sessions", "database:analytics", "database:events", "database:main", "queue:jobs", "service:billing", "service:orders",
            "static_site:web", "third_party:sendgrid", "third_party:stripe",
        ]
        kinds = sorted(r["kind"] for r in body["relations"])
        assert kinds == ["call", "call", "link", "link", "link", "link", "link", "link", "link", "use", "use"]

    def test_extraction_error_is_typed_json(self, repo, static):
        (repo / "infra").mkdir()
        (repo / "infra" / "broken.tf").write_text('resource "x" "y" {\n')
        r = TestClient(create_app(repo, static_dir=static)).get("/api/graph")
        assert r.status_code == 422
        assert r.json()["error"] == "TERRAFORM_PARSE_ERROR"
        assert "infra/broken.tf" in r.json()["message"]


class TestEditsApi:
    def test_add_then_read_back(self, repo, static):
        c = TestClient(create_app(repo, static_dir=static))
        r = c.post("/api/edits", json={"op": "add_database", "name": "main", "engine": "postgres", "size": "small"})
        assert r.status_code == 200
        assert r.json()["created"] == ["infra/main_db.tf", "infra/providers.tf"]
        assert [n["id"] for n in c.get("/api/graph").json()["nodes"]] == ["database:main"]

    def test_every_op_is_routed(self, repo, static):
        c = TestClient(create_app(repo, static_dir=static))
        steps = [
            {"op": "add_service", "name": "orders", "framework": "fastapi", "exposure": "public"},
            {"op": "add_database", "name": "main", "engine": "postgres", "size": "small"},
            {"op": "link", "service": "orders", "database": "main", "access": "ro"},
            {"op": "set_stack", "node_id": "service:orders", "props": {"max_instances": 5}},
            {"op": "unlink", "service": "orders", "database": "main"},
            {"op": "remove", "node_id": "database:main"},
            {"op": "add_static_site", "name": "web", "framework": "react"},
            {"op": "add_service", "name": "billing", "framework": "django"},
            {"op": "call", "source": "static_site:web", "target": "service:orders"},
            {"op": "call", "source": "service:orders", "target": "service:billing"},
            {"op": "uncall", "source": "service:orders", "target": "service:billing"},
            {"op": "use_third_party", "service": "orders", "third_party": "stripe"},
            {"op": "drop_third_party", "service": "orders", "third_party": "stripe"},
            {"op": "add_cache", "name": "sessions", "size": "small"},
            {"op": "link_cache", "service": "orders", "cache": "sessions"},
            {"op": "unlink_cache", "service": "orders", "cache": "sessions"},
        ]
        for step in steps:
            r = c.post("/api/edits", json=step)
            assert r.status_code == 200, (step, r.json())

    def test_edit_error_is_typed_json(self, repo, static):
        c = TestClient(create_app(repo, static_dir=static))
        r = c.post("/api/edits", json={"op": "remove", "node_id": "service:nope"})
        assert r.status_code == 422
        assert r.json()["error"] == "UNKNOWN_NODE"

    def test_malformed_edit(self, repo, static):
        c = TestClient(create_app(repo, static_dir=static))
        for body in ({"op": "explode"}, {"op": "add_database", "name": "x"}):
            r = c.post("/api/edits", json=body)
            assert r.status_code == 422
            assert r.json()["error"] == "INVALID_EDIT"


class TestCaching:
    """A rebuilt UI must show up on reload: the page is never cached, hashed assets are."""

    @pytest.mark.parametrize("path", ["/", "/some/deep/link"])
    def test_index_is_never_cached(self, repo, static, path):
        r = client(repo, static).get(path)
        assert r.headers["cache-control"] == "no-cache"

    def test_hashed_assets_are_cached_for_good(self, repo, static):
        r = client(repo, static).get("/assets/app.js")
        assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
