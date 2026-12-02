"""Edit commands: concept edit -> code patch -> re-extract -> must equal the predicted graph."""

import shutil
import subprocess
from pathlib import Path

import pytest

from common_ground.concepts import Kind
from common_ground.config import CONFIG_FILE
from common_ground.edits import AddDatabase, AddService, EditError, Link, Remove, SetStack, Unlink, apply
from common_ground.extract import extract

FIXTURES = Path(__file__).parent / "fixtures"
HAS_TERRAFORM = shutil.which("terraform") is not None


def snapshot(repo: Path) -> dict[str, bytes]:
    return {str(p.relative_to(repo)): p.read_bytes() for p in sorted(repo.rglob("*")) if p.is_file()}


@pytest.fixture
def empty(tmp_path: Path) -> Path:
    (tmp_path / CONFIG_FILE).write_text('provider = "gcp"\nregion = "europe-west1"\n')
    return tmp_path


@pytest.fixture
def gcp(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURES / "gcp_basic", repo)
    return repo


class TestAddDatabase:
    def test_first_edit_in_empty_repo_bootstraps_provider_and_adds_db(self, empty):
        result = apply(empty, AddDatabase("main", engine="postgres", size="small"))

        assert result.created == ["infra/main_db.tf", "infra/providers.tf"]
        node = extract(empty).get("database:main")
        assert node.props == {"engine": "postgres", "size": "small"}
        assert node.source_refs[0].path == "infra/main_db.tf"

    def test_generated_block(self, empty):
        apply(empty, AddDatabase("main", engine="mysql", size="medium"))
        assert (empty / "infra" / "main_db.tf").read_text() == '''\
resource "google_sql_database_instance" "main" {
  name                = "main"
  database_version    = "MYSQL_8_0"
  region              = "europe-west1"
  deletion_protection = true

  settings {
    tier = "db-custom-2-7680"
  }
}
'''

    @pytest.mark.skipif(not HAS_TERRAFORM, reason="terraform not installed")
    def test_generated_files_are_terraform_fmt_clean(self, empty):
        apply(empty, AddDatabase("main", engine="postgres", size="large"))
        r = subprocess.run(["terraform", "fmt", "-check", "-recursive", str(empty / "infra")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr

    def test_existing_provider_is_not_bootstrapped_again(self, gcp):
        result = apply(gcp, AddDatabase("cache", engine="postgres", size="small"))
        assert result.created == ["infra/cache_db.tf"]

    def test_existing_repo_keeps_every_other_byte(self, gcp):
        before = snapshot(gcp)
        apply(gcp, AddDatabase("cache", engine="postgres", size="small"))
        after = snapshot(gcp)
        del after["infra/cache_db.tf"]
        assert after == before


class TestAddService:
    def test_fastapi_service_in_empty_repo(self, empty):
        result = apply(empty, AddService("orders", framework="fastapi", exposure="public",
                                         min_instances=0, max_instances=3))
        assert result.created == [
            "infra/orders.tf",
            "infra/providers.tf",
            "services/orders/Dockerfile",
            "services/orders/pyproject.toml",
            "services/orders/src/orders/__init__.py",
            "services/orders/src/orders/main.py",
        ]
        node = extract(empty).get("service:orders")
        assert node.props == {"framework": "fastapi", "exposure": "public",
                              "min_instances": 0, "max_instances": 3, "ui": "none",
                              "image": "us-docker.pkg.dev/cloudrun/container/hello"}  # until you set yours

    def test_generated_fastapi_app_answers_health(self, empty):
        import runpy
        from fastapi.testclient import TestClient

        apply(empty, AddService("orders", framework="fastapi"))
        module = runpy.run_path(str(empty / "services/orders/src/orders/main.py"))
        r = TestClient(module["app"]).get("/health")
        assert r.json() == {"status": "ok"}

    def test_django_service_compiles_and_reads_back(self, empty):
        import py_compile

        apply(empty, AddService("billing", framework="django"))
        files = sorted((empty / "services/billing").rglob("*.py"))
        assert {f.name for f in files} >= {"manage.py", "settings.py", "urls.py", "wsgi.py"}
        for f in files:
            py_compile.compile(str(f), doraise=True)
        assert extract(empty).get("service:billing").props["framework"] == "django"

    def test_defaults_are_internal_and_scale_to_zero(self, empty):
        apply(empty, AddService("api", framework="fastapi"))
        props = extract(empty).get("service:api").props
        assert (props["exposure"], props["min_instances"], props["max_instances"]) == ("internal", 0, 3)

    def test_hyphenated_name_gives_a_valid_python_package(self, empty):
        apply(empty, AddService("order-api", framework="fastapi"))
        assert (empty / "services/order-api/src/order_api/main.py").exists()

    @pytest.mark.skipif(not HAS_TERRAFORM, reason="terraform not installed")
    def test_terraform_fmt_clean(self, empty):
        apply(empty, AddService("orders", framework="django", exposure="public", max_instances=10))
        r = subprocess.run(["terraform", "fmt", "-check", "-recursive", str(empty / "infra")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr

    def test_custom_paths_are_used(self, empty):
        (empty / CONFIG_FILE).write_text('provider = "gcp"\n\n[paths]\ninfra = "tf"\nservices = "apps"\n')
        result = apply(empty, AddService("orders", framework="fastapi"))
        assert "tf/orders.tf" in result.created
        assert "apps/orders/pyproject.toml" in result.created


def links(repo):
    g = extract(repo)
    return {(r.source, r.target): r.props["access"] for n in g.nodes_at(1) for r in g.relations_from(n.id)
            if r.kind == "link" and r.target.startswith("database:")}


class TestLink:
    def test_new_link_adds_connection_and_access_env(self, gcp):
        result = apply(gcp, Link("billing", "analytics", access="ro"))
        assert result.changed == ["infra/services.tf"]
        assert links(gcp)[("service:billing", "database:analytics")] == "ro"
        text = (gcp / "infra/services.tf").read_text()
        assert "value = google_sql_database_instance.analytics.connection_name" in text
        assert 'name  = "ANALYTICS_DB_ACCESS"' in text

    def test_changing_access_updates_only_the_access_env(self, gcp):
        apply(gcp, Link("billing", "analytics", access="ro"))
        before = (gcp / "infra/services.tf").read_text()
        apply(gcp, Link("billing", "analytics", access="rw"))
        after = (gcp / "infra/services.tf").read_text()
        assert links(gcp)[("service:billing", "database:analytics")] == "rw"
        assert after == before.replace('value = "ro"', 'value = "rw"')

    def test_hand_written_link_gets_an_access_env(self, gcp):
        apply(gcp, Link("orders", "main", access="ro"))
        assert links(gcp)[("service:orders", "database:main")] == "ro"
        assert "DB_CONNECTION" in (gcp / "infra/services.tf").read_text()  # theirs, kept

    def test_link_in_a_fresh_repo(self, empty):
        apply(empty, AddService("orders", framework="fastapi"))
        apply(empty, AddDatabase("main", engine="postgres", size="small"))
        apply(empty, Link("orders", "main"))
        assert links(empty) == {("service:orders", "database:main"): "rw"}

    def test_unlink_removes_what_link_added(self, gcp):
        before = (gcp / "infra/services.tf").read_text()
        apply(gcp, Link("billing", "analytics", access="ro"))
        apply(gcp, Unlink("billing", "analytics"))
        assert (gcp / "infra/services.tf").read_text() == before

    def test_unlink_removes_hand_written_env_reference(self, gcp):
        apply(gcp, Unlink("orders", "main"))
        assert ("service:orders", "database:main") not in links(gcp)

    def test_unlink_refuses_references_it_cannot_remove(self, gcp):
        # billing reaches main through a Cloud SQL volume, not an env var
        before = snapshot(gcp)
        with pytest.raises(EditError) as e:
            apply(gcp, Unlink("billing", "main"))
        assert e.value.code == "ROUND_TRIP_MISMATCH"
        assert snapshot(gcp) == before

    @pytest.mark.parametrize("edit, code", [
        (Link("nope", "main"), "UNKNOWN_NODE"),
        (Link("orders", "nope"), "UNKNOWN_NODE"),
        (Link("orders", "main", access="admin"), "INVALID_VALUE"),
        (Unlink("billing", "analytics"), "NOT_LINKED"),
    ])
    def test_refusals(self, gcp, edit, code):
        with pytest.raises(EditError) as e:
            apply(gcp, edit)
        assert e.value.code == code


class TestSetStack:
    def test_exposure_changes_only_the_ingress_value(self, gcp):
        before = (gcp / "infra/services.tf").read_text()
        apply(gcp, SetStack("service:orders", {"exposure": "internal"}))
        after = (gcp / "infra/services.tf").read_text()
        assert after == before.replace(
            'ingress  = "INGRESS_TRAFFIC_ALL"', 'ingress  = "INGRESS_TRAFFIC_INTERNAL_ONLY"'
        )

    def test_scaling_creates_the_missing_block(self, gcp):
        apply(gcp, SetStack("service:billing", {"min_instances": 1, "max_instances": 5}))
        props = extract(gcp).get("service:billing").props
        assert (props["min_instances"], props["max_instances"]) == (1, 5)

    def test_database_size(self, gcp):
        apply(gcp, SetStack("database:main", {"size": "large"}))
        assert extract(gcp).get("database:main").props["size"] == "large"
        assert 'tier = "db-custom-8-30720"' in (gcp / "infra/database.tf").read_text()

    @pytest.mark.parametrize("node, props, code", [
        ("service:orders", {"framework": "django"}, "IMMUTABLE"),
        ("database:main", {"engine": "mysql"}, "IMMUTABLE"),
        ("service:orders", {"colour": "blue"}, "INVALID_VALUE"),
        ("service:orders", {"exposure": "secret"}, "INVALID_VALUE"),
        ("service:orders", {"min_instances": 20}, "INVALID_VALUE"),  # max is 10
        ("database:main", {"size": "huge"}, "INVALID_VALUE"),
        ("service:nope", {"exposure": "public"}, "UNKNOWN_NODE"),
    ])
    def test_refusals(self, gcp, node, props, code):
        before = snapshot(gcp)
        with pytest.raises(EditError) as e:
            apply(gcp, SetStack(node, props))
        assert e.value.code == code
        assert snapshot(gcp) == before


class TestRemove:
    def test_remove_database_keeps_the_rest_of_its_file(self, gcp):
        apply(gcp, Remove("database:analytics"))
        text = (gcp / "infra/database.tf").read_text()
        assert "analytics" not in text and '"main"' in text

    def test_linked_database_is_in_use(self, gcp):
        with pytest.raises(EditError) as e:
            apply(gcp, Remove("database:main"))
        assert e.value.code == "IN_USE"
        assert "service:billing" in str(e.value) and "service:orders" in str(e.value)

    def test_remove_service_deletes_its_now_empty_file_but_keeps_its_code(self, empty):
        apply(empty, AddService("orders", framework="fastapi"))
        result = apply(empty, Remove("service:orders"))
        assert result.deleted == ["infra/orders.tf"]
        assert (empty / "services/orders/src/orders/main.py").exists()
        assert any("services/orders" in n for n in result.notes)
        assert extract(empty).nodes_at(1) == []

    def test_remove_unknown(self, gcp):
        with pytest.raises(EditError) as e:
            apply(gcp, Remove("service:nope"))
        assert e.value.code == "UNKNOWN_NODE"


class TestRefusals:
    @pytest.mark.parametrize(
        "edit, code",
        [
            (AddDatabase("main", engine="postgres", size="small"), "ALREADY_EXISTS"),
            (AddDatabase("Bad_Name", engine="postgres", size="small"), "INVALID_NAME"),
            (AddDatabase("x", engine="oracle", size="small"), "INVALID_VALUE"),
            (AddDatabase("x", engine="postgres", size="huge"), "INVALID_VALUE"),
            (AddService("orders", framework="fastapi"), "ALREADY_EXISTS"),
            (AddService("providers", framework="fastapi"), "INVALID_NAME"),
            (AddService("x", framework="flask"), "INVALID_VALUE"),
            (AddService("x", framework="fastapi", exposure="secret"), "INVALID_VALUE"),
            (AddService("x", framework="fastapi", min_instances=5, max_instances=2), "INVALID_VALUE"),
            (AddService("x", framework="fastapi", min_instances=-1), "INVALID_VALUE"),
        ],
    )
    def test_refused_edits_leave_the_repo_untouched(self, gcp, edit, code):
        before = snapshot(gcp)
        with pytest.raises(EditError) as e:
            apply(gcp, edit)
        assert e.value.code == code
        assert snapshot(gcp) == before

    def test_existing_service_folder_is_never_overwritten(self, gcp):
        (gcp / "services" / "payments").mkdir()
        (gcp / "services" / "payments" / "app.py").write_text("# mine\n")
        with pytest.raises(EditError) as e:
            apply(gcp, AddService("payments", framework="fastapi"))
        assert e.value.code == "PATH_TAKEN"
        assert (gcp / "services" / "payments" / "app.py").read_text() == "# mine\n"

    def test_path_taken(self, gcp):
        (gcp / "infra" / "cache_db.tf").write_text("# mine\n")
        with pytest.raises(EditError) as e:
            apply(gcp, AddDatabase("cache", engine="postgres", size="small"))
        assert e.value.code == "PATH_TAKEN"
        assert (gcp / "infra" / "cache_db.tf").read_text() == "# mine\n"

    def test_round_trip_mismatch_rolls_everything_back(self, empty, monkeypatch):
        from common_ground.providers import gcp as gcp_provider

        # a renderer bug: asks for postgres, writes mysql
        real = gcp_provider.render_database
        monkeypatch.setattr(gcp_provider, "render_database",
                            lambda name, engine, size, region: real(name, "mysql", size, region))
        before = snapshot(empty)
        with pytest.raises(EditError) as e:
            apply(empty, AddDatabase("main", engine="postgres", size="small"))
        assert e.value.code == "ROUND_TRIP_MISMATCH"
        assert snapshot(empty) == before
        assert not (empty / "infra").exists()
