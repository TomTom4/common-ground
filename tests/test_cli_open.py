"""End-to-end: run the real `open` command as a subprocess and talk to it over HTTP."""

import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from common_ground.config import CONFIG_FILE


def start(repo: Path, stdin: str = "") -> tuple[subprocess.Popen, dict[str, str]]:
    proc = subprocess.Popen(
        [sys.executable, "-m", "common_ground.cli", "open", str(repo), "--no-browser", "--port", "0"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if stdin:
        proc.stdin.write(stdin)
    proc.stdin.close()
    fields: dict[str, str] = {}
    for line in proc.stdout:
        key, _, value = line.strip().partition(": ")
        fields[key] = value
        if key == "next_step":
            break
    return proc, fields


@pytest.fixture
def running():
    procs = []

    def _run(repo, stdin=""):
        proc, fields = start(repo, stdin)
        procs.append(proc)
        return proc, fields

    yield _run
    for p in procs:
        p.terminate()
        p.wait(timeout=5)


def test_open_prints_url_and_serves_api(tmp_path, running):
    (tmp_path / CONFIG_FILE).write_text('provider = "aws"\n')
    _, fields = running(tmp_path)

    assert fields["url"].startswith("http://127.0.0.1:")
    assert "next_step" in fields
    r = httpx.get(fields["url"] + "/api/config", timeout=5)
    assert r.json()["provider"] == "aws"
    assert httpx.get(fields["url"] + "/api/graph", timeout=5).json()["nodes"] == []


def test_open_without_config_asks_init_questions_first(tmp_path, running):
    _, fields = running(tmp_path, stdin="gcp\n\n")

    assert 'provider = "gcp"' in (tmp_path / CONFIG_FILE).read_text()
    assert httpx.get(fields["url"] + "/api/config", timeout=5).json()["region"] == "europe-west1"
