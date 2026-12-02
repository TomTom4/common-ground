"""The same concept edits on every cloud must give the same concepts."""

import shutil
import subprocess
from pathlib import Path

import pytest

from common_ground.config import CONFIG_FILE
from common_ground.edits import AddDatabase, AddService, EditError, Link, Remove, SetStack, Unlink, apply
from common_ground.extract import extract

FIXTURES = Path(__file__).parent / "fixtures"
HAS_TERRAFORM = shutil.which("terraform") is not None


def shape(repo):
    g = extract(repo)
    nodes = {n.id: dict(n.props) for n in g.nodes_at(1)}
    links = {(r.source, r.target): r.props["access"] for n in g.nodes_at(1) for r in g.relations_from(n.id)
             if r.kind == "link"}
    return nodes, links


@pytest.fixture(params=["gcp", "aws"])
def empty(request, tmp_path: Path) -> Path:
    (tmp_path / CONFIG_FILE).write_text(f'provider = "{request.param}"\n')
    return tmp_path


def fmt_clean(repo: Path) -> None:
    if HAS_TERRAFORM:
        r = subprocess.run(["terraform", "fmt", "-check", "-recursive", str(repo / "infra")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr


def test_full_scenario(empty):
    svc = {"framework": "fastapi", "exposure": "public", "min_instances": 0, "max_instances": 3, "ui": "none"}
    db = {"engine": "postgres", "size": "small"}

    apply(empty, AddService("orders", framework="fastapi", exposure="public"))
    assert shape(empty) == ({"service:orders": svc}, {})
    fmt_clean(empty)

    apply(empty, AddDatabase("main", engine="postgres", size="small"))
    apply(empty, Link("orders", "main", access="ro"))
    assert shape(empty)[1] == {("service:orders", "database:main"): "ro"}

    apply(empty, Link("orders", "main", access="rw"))
    assert shape(empty)[1] == {("service:orders", "database:main"): "rw"}

    apply(empty, SetStack("service:orders", {"exposure": "internal", "min_instances": 1, "max_instances": 4}))
    apply(empty, SetStack("database:main", {"size": "large"}))
    nodes, _ = shape(empty)
    assert nodes["service:orders"] == {**svc, "exposure": "internal", "min_instances": 1, "max_instances": 4}
    assert nodes["database:main"] == {**db, "size": "large"}
    fmt_clean(empty)

    apply(empty, Unlink("orders", "main"))
    assert shape(empty)[1] == {}

    apply(empty, Remove("database:main"))
    apply(empty, Remove("service:orders"))
    assert shape(empty) == ({}, {})
    assert sorted(p.name for p in (empty / "infra").iterdir()) == ["providers.tf"]


def test_aws_generated_service_resources(tmp_path):
    (tmp_path / CONFIG_FILE).write_text('provider = "aws"\nregion = "eu-west-1"\n')
    apply(tmp_path, AddService("orders", framework="fastapi"))
    text = (tmp_path / "infra" / "orders.tf").read_text()
    for needle in ('resource "aws_ecs_service" "orders"', 'resource "aws_ecs_task_definition" "orders"',
                   'resource "aws_appautoscaling_target" "orders"', "orders_env = {",
                   "environment = [for k, v in local.orders_env : { name = k, value = v }]"):
        assert needle in text
    providers = (tmp_path / "infra" / "providers.tf").read_text()
    assert 'region = "eu-west-1"' in providers and 'resource "aws_ecs_cluster" "main"' in providers


def test_aws_hand_written_service_without_env_local_is_refused(tmp_path):
    repo = tmp_path / "r"
    shutil.copytree(FIXTURES / "aws_basic", repo)
    with pytest.raises(EditError) as e:
        apply(repo, Link("billing", "analytics"))
    assert e.value.code == "UNSUPPORTED_LAYOUT"
    assert "billing_env" in str(e.value)


def test_aws_hand_written_link_unlinks_by_value(tmp_path):
    repo = tmp_path / "r"
    shutil.copytree(FIXTURES / "aws_basic", repo)
    apply(repo, Unlink("orders", "main"))  # removes DB_CONNECTION = aws_db_instance.main.endpoint
    assert ("service:orders", "database:main") not in shape(repo)[1]
