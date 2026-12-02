"""The agent loop, end to end: a real server, the real CLI, real HTTP.

UI -> POST /api/requests -> `common-ground poll` prints it -> the agent edits code
-> `common-ground reply` -> the UI sees the reply.
"""

import json
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from websockets.sync.client import connect

from common_ground.config import CONFIG_FILE
from test_cli_open import running  # noqa: F401  (fixture: starts the real CLI)


def cli(*args: str, timeout: float = 15) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "common_ground.cli", *args],
                          capture_output=True, text=True, timeout=timeout)


def fields(out: str) -> dict[str, str]:
    return {k: v for k, _, v in (line.partition(": ") for line in out.splitlines()) if v}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / CONFIG_FILE).write_text('provider = "gcp"\n')
    return tmp_path


def wait_for_agent(url: str) -> None:
    for _ in range(100):
        if httpx.get(url + "/api/requests", timeout=5).json()["agents_listening"] > 0:
            return
        time.sleep(0.05)
    raise AssertionError("poll never connected")


def ask(url: str, text: str, node_id: str | None = None) -> str:
    r = httpx.post(url + "/api/requests", json={"text": text, "node_id": node_id}, timeout=5)
    assert r.status_code == 200, r.text
    return r.json()["id"]


# ---- one server per repo ---------------------------------------------------------


def test_second_open_reuses_the_running_server(repo, running):  # noqa: F811
    _, first = running(repo)
    r = cli("open", str(repo), "--no-browser", "--port", "0")
    assert r.returncode == 0, r.stderr
    out = fields(r.stdout)
    assert out["url"] == first["url"]
    assert out["status"] == "already_running"


def test_poll_without_a_server_is_a_typed_error(repo):
    r = cli("poll", str(repo), "--timeout", "1")
    assert r.returncode == 1
    assert r.stdout == ""
    assert "error: NO_SERVER" in r.stderr
    assert "common-ground open" in r.stderr


def test_stopped_server_is_forgotten(repo, running):  # noqa: F811
    proc, _ = running(repo)
    proc.terminate()
    proc.wait(timeout=5)
    assert "error: NO_SERVER" in cli("poll", str(repo), "--timeout", "1").stderr


# ---- poll and reply --------------------------------------------------------------


def test_poll_prints_the_request_with_its_context(repo, running):  # noqa: F811
    _, srv = running(repo)
    poll = subprocess.Popen([sys.executable, "-m", "common_ground.cli", "poll", str(repo)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    wait_for_agent(srv["url"])
    rid = ask(srv["url"], "add a redis cache for orders", node_id="service:orders")
    out, err = poll.communicate(timeout=10)

    assert poll.returncode == 0, err
    got = fields(out)
    assert got["request"] == rid
    assert got["text"] == "add a redis cache for orders"
    assert got["about"] == "service:orders"
    assert got["repo"] == str(repo.resolve())
    assert f"common-ground reply {rid}" in got["next_step"]


def test_poll_times_out_cleanly(repo, running):  # noqa: F811
    running(repo)
    r = cli("poll", str(repo), "--timeout", "1")
    assert r.returncode == 0, r.stderr
    assert fields(r.stdout)["status"] == "no_request"
    assert "poll" in fields(r.stdout)["next_step"]


def test_requests_come_out_in_order_and_only_once(repo, running):  # noqa: F811
    _, srv = running(repo)
    first, second = ask(srv["url"], "one"), ask(srv["url"], "two")
    assert fields(cli("poll", str(repo), "--timeout", "2").stdout)["request"] == first
    assert fields(cli("poll", str(repo), "--timeout", "2").stdout)["request"] == second
    assert fields(cli("poll", str(repo), "--timeout", "1").stdout)["status"] == "no_request"


def test_multi_line_request_text_is_kept(repo, running):  # noqa: F811
    _, srv = running(repo)
    ask(srv["url"], "add a cache\nkeep it small")
    out = cli("poll", str(repo), "--timeout", "2").stdout
    assert "text: add a cache\n  keep it small\n" in out


def test_reply_reaches_the_ui(repo, running):  # noqa: F811
    _, srv = running(repo)
    rid = ask(srv["url"], "add a redis cache")
    cli("poll", str(repo), "--timeout", "2")
    with connect(srv["url"].replace("http://", "ws://") + "/api/events", open_timeout=5) as ws:
        r = cli("reply", rid, "Added redis: infra/cache.tf", "--repo", str(repo))
        assert r.returncode == 0, r.stderr
        assert fields(r.stdout)["status"] == "replied"
        assert json.loads(ws.recv(timeout=5)) == {"type": "requests_changed"}

    req = httpx.get(srv["url"] + "/api/requests", timeout=5).json()["requests"][0]
    assert req["id"] == rid
    assert req["status"] == "answered"
    assert req["replies"] == ["Added redis: infra/cache.tf"]


def test_reply_to_an_unknown_request(repo, running):  # noqa: F811
    running(repo)
    r = cli("reply", "r99", "hello", "--repo", str(repo))
    assert r.returncode == 1
    assert "error: UNKNOWN_REQUEST" in r.stderr


def test_request_statuses_and_listening_agents(repo, running):  # noqa: F811
    _, srv = running(repo)
    url = srv["url"]
    assert httpx.get(url + "/api/requests", timeout=5).json() == {"requests": [], "agents_listening": 0}
    rid = ask(url, "do something")
    status = lambda: httpx.get(url + "/api/requests", timeout=5).json()["requests"][0]["status"]  # noqa: E731
    assert status() == "waiting"
    cli("poll", str(repo), "--timeout", "2")
    assert status() == "working"
    cli("reply", rid, "done", "--repo", str(repo))
    assert status() == "answered"


def test_empty_request_is_refused(repo, running):  # noqa: F811
    _, srv = running(repo)
    r = httpx.post(srv["url"] + "/api/requests", json={"text": "  "}, timeout=5)
    assert r.status_code == 422
    assert r.json()["error"] == "INVALID_REQUEST"


def test_ctrl_c_stops_the_editor_even_while_an_agent_polls(repo, running):  # noqa: F811
    import signal
    proc, srv = running(repo)
    poll = subprocess.Popen([sys.executable, "-m", "common_ground.cli", "poll", str(repo)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    wait_for_agent(srv["url"])
    started = time.monotonic()
    proc.send_signal(signal.SIGINT)
    proc.wait(timeout=10)
    assert time.monotonic() - started < 5
    _, err = poll.communicate(timeout=10)
    assert poll.returncode == 1
    assert "error: NO_SERVER" in err
