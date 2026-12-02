"""Which repos have a running editor: one small JSON record per repo.

Records live in the user's cache (never in the repo), keyed by the repo's real
path. A record whose process is gone, or whose server doesn't answer, is stale
and ignored.
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Running:
    url: str
    pid: int
    repo: str


def _dir() -> Path:
    override = os.environ.get("COMMON_GROUND_STATE_DIR")
    return Path(override) if override else Path.home() / ".cache" / "common-ground" / "servers"


def _file(repo: Path) -> Path:
    key = hashlib.sha256(str(repo.resolve()).encode()).hexdigest()[:16]
    return _dir() / f"{key}.json"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _answers(url: str) -> bool:
    try:
        with urllib.request.urlopen(url + "/api/config", timeout=1) as r:
            return r.status == 200
    except OSError:
        return False


def find(repo: Path) -> Running | None:
    path = _file(repo)
    try:
        record = Running(**json.loads(path.read_text()))
    except (OSError, ValueError, TypeError):
        return None
    if _alive(record.pid) and _answers(record.url):
        return record
    path.unlink(missing_ok=True)  # stale
    return None


def save(repo: Path, url: str) -> None:
    path = _file(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(Running(url, os.getpid(), str(repo.resolve())))))


def forget(repo: Path) -> None:
    """Remove the record, only if it is this process's."""
    path = _file(repo)
    try:
        if json.loads(path.read_text())["pid"] == os.getpid():
            path.unlink()
    except (OSError, ValueError, KeyError):
        pass
