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




def _shape(graph: ConceptGraph):
    """Concepts without code locations: what must be equal across clouds."""
    nodes = {(n.id, tuple(sorted(n.props.items()))) for n in graph.nodes_at(1)}
    links = {(r.source, r.target, tuple(sorted(r.props.items())))
             for n in graph.nodes_at(1) for r in graph.relations_from(n.id)}
    return nodes, links


def test_aws_and_gcp_fixtures_give_the_same_concepts():
    assert _shape(extract(FIXTURES / "aws_basic")) == _shape(extract(FIXTURES / "gcp_basic"))


def test_aws_source_refs_point_at_ecs_and_rds():
    g = extract(FIXTURES / "aws_basic")
    assert g.get("service:orders").source_refs[0] == SourceRef("infra/services.tf", "aws_ecs_service.orders")
    assert g.get("database:main").source_refs[0] == SourceRef("infra/database.tf", "aws_db_instance.main")


def test_aws_access_comes_from_the_env_local(tmp_path):
    shutil.copytree(FIXTURES / "aws_basic", tmp_path / "r")
    tf = tmp_path / "r" / "infra" / "services.tf"
    tf.write_text(tf.read_text().replace(
        "DB_CONNECTION = aws_db_instance.main.endpoint",
        'DB_CONNECTION = aws_db_instance.main.endpoint\n    MAIN_DB_ACCESS = "ro"'))
    g = extract(tmp_path / "r")
    assert g.relations_from("service:orders")[0].props == {"access": "ro"}
