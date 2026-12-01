import shutil
from pathlib import Path

import pytest

from common_ground.concepts import ConceptGraph, Kind, Node, Relation, RelationKind, SourceRef
from common_ground.config import CONFIG_FILE
from common_ground.extract import ExtractError, extract

FIXTURES = Path(__file__).parent / "fixtures"


def svc(name, address_file, **props):
    return Node.create(
        Kind.SERVICE, name, props,
        [SourceRef(f"infra/{address_file}", f"google_cloud_run_v2_service.{name}")],
    )


def db(name, **props):
    return Node.create(
        Kind.DATABASE, name, props,
        [SourceRef("infra/database.tf", f"google_sql_database_instance.{name}")],
    )


def test_gcp_basic_golden():
    expected = ConceptGraph()
    expected.add(svc("orders", "services.tf", framework="fastapi", exposure="public",
                     min_instances=1, max_instances=10))
    expected.add(svc("billing", "services.tf", framework="django", exposure="internal",
                     min_instances=0, max_instances=100))
    expected.add(db("main", engine="postgres", size="medium"))
    expected.add(db("analytics", engine="mysql", size="small"))
    # env var reference and Cloud SQL volume both count as a link
    expected.link(Relation(RelationKind.LINK, "service:orders", "database:main", {"access": "rw"}))
    expected.link(Relation(RelationKind.LINK, "service:billing", "database:main", {"access": "rw"}))

    assert extract(FIXTURES / "gcp_basic") == expected


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / CONFIG_FILE).write_text('provider = "gcp"\n')
    return tmp_path


def test_empty_repo_gives_empty_graph(repo):
    assert extract(repo) == ConceptGraph()


def test_service_without_folder_has_unknown_framework(repo):
    (repo / "infra").mkdir()
    (repo / "infra" / "main.tf").write_text(
        'resource "google_cloud_run_v2_service" "api" {\n  name = "api"\n}\n'
    )
    node = extract(repo).get("service:api")
    assert node.props["framework"] == "unknown"
    assert node.props["exposure"] == "public"  # Cloud Run default ingress is ALL


def test_custom_infra_and_services_paths(tmp_path):
    shutil.copytree(FIXTURES / "gcp_basic", tmp_path / "r")
    r = tmp_path / "r"
    (r / "infra").rename(r / "tf")
    (r / "services").rename(r / "apps")
    (r / CONFIG_FILE).write_text('provider = "gcp"\n\n[paths]\ninfra = "tf"\nservices = "apps"\n')

    graph = extract(r)
    orders = graph.get("service:orders")
    assert orders.props["framework"] == "fastapi"
    assert orders.source_refs[0].path == "tf/services.tf"


def test_invalid_hcl_is_a_typed_error_naming_the_file(repo):
    (repo / "infra").mkdir()
    (repo / "infra" / "broken.tf").write_text('resource "x" "y" {\n')
    with pytest.raises(ExtractError) as e:
        extract(repo)
    assert e.value.code == "TERRAFORM_PARSE_ERROR"
    assert "infra/broken.tf" in str(e.value)


def test_aws_provider_is_not_supported_yet(repo):
    (repo / CONFIG_FILE).write_text('provider = "aws"\n')
    with pytest.raises(ExtractError) as e:
        extract(repo)
    assert e.value.code == "PROVIDER_NOT_IMPLEMENTED"
