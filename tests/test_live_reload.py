"""Real server + real WebSocket: file changes on disk are pushed to the browser."""

import json
import shutil
from pathlib import Path

import httpx
import pytest
from websockets.sync.client import connect

from test_cli_open import running  # noqa: F401  (fixture: starts the real CLI)

FIXTURES = Path(__file__).parent / "fixtures"
DB = 'resource "google_sql_database_instance" "extra" {\n  database_version = "POSTGRES_16"\n}\n'


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    shutil.copytree(FIXTURES / "gcp_basic", r)
    (r / "README.md").write_text("hello\n")
    return r


def events(url: str):
    return connect(url.replace("http://", "ws://") + "/api/events", open_timeout=5)


def test_tf_change_is_pushed(repo, running):  # noqa: F811
    _, fields = running(repo)
    with events(fields["url"]) as ws:
        (repo / "infra" / "extra.tf").write_text(DB)
        assert json.loads(ws.recv(timeout=5)) == {"type": "graph_changed"}


def test_service_code_change_is_pushed(repo, running):  # noqa: F811
    _, fields = running(repo)
    with events(fields["url"]) as ws:
        (repo / "services" / "orders" / "pyproject.toml").write_text('[project]\nname = "orders"\n')
        assert json.loads(ws.recv(timeout=5)) == {"type": "graph_changed"}


def test_unrelated_change_is_not_pushed(repo, running):  # noqa: F811
    _, fields = running(repo)
    with events(fields["url"]) as ws:
        (repo / "README.md").write_text("changed\n")
        with pytest.raises(TimeoutError):
            ws.recv(timeout=1.5)


def test_burst_of_changes_gives_one_event(repo, running):  # noqa: F811
    _, fields = running(repo)
    with events(fields["url"]) as ws:
        for i in range(5):
            (repo / "infra" / f"x{i}.tf").write_text(f"# {i}\n")
        assert json.loads(ws.recv(timeout=5)) == {"type": "graph_changed"}
        with pytest.raises(TimeoutError):
            ws.recv(timeout=1.0)


def test_edit_through_the_api_is_pushed(repo, running):  # noqa: F811
    _, fields = running(repo)
    with events(fields["url"]) as ws:
        r = httpx.post(fields["url"] + "/api/edits", timeout=5,
                       json={"op": "add_database", "name": "cache", "engine": "postgres", "size": "small"})
        assert r.status_code == 200
        assert json.loads(ws.recv(timeout=5)) == {"type": "graph_changed"}
