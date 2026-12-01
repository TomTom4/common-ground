"""Read Terraform files into plain resource records. No concepts here."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import hcl2


class TerraformParseError(Exception):
    def __init__(self, path: str, detail: str) -> None:
        super().__init__(f"{path}: {detail}")
        self.path = path


@dataclass(frozen=True)
class Resource:
    type: str
    label: str
    body: dict[str, Any]
    path: str  # relative to the repo, posix style

    @property
    def address(self) -> str:
        return f"{self.type}.{self.label}"


def unquote(value: Any) -> Any:
    """python-hcl2 keeps string quotes ('"x"'); expressions look like '${...}'."""
    if isinstance(value, str) and len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1]
    return value


def block(body: dict[str, Any], *path: str) -> dict[str, Any]:
    """Follow nested blocks (each one a single-item list); {} when absent."""
    current: Any = body
    for key in path:
        items = current.get(key) if isinstance(current, dict) else None
        if not items:
            return {}
        current = items[0]
    return current


def read_dir(directory: Path, repo: Path) -> list[Resource]:
    if not directory.is_dir():
        return []
    resources: list[Resource] = []
    for tf in sorted(directory.glob("*.tf")):
        rel = tf.relative_to(repo).as_posix()
        try:
            parsed = hcl2.loads(tf.read_text())
        except Exception as e:  # the parser raises several unrelated types
            raise TerraformParseError(rel, str(e).splitlines()[0] if str(e) else type(e).__name__) from None
        for entry in parsed.get("resource", []):
            for rtype, by_label in entry.items():
                for label, body in by_label.items():
                    resources.append(Resource(unquote(rtype), unquote(label), body, rel))
    return resources


def has_provider(directory: Path, name: str) -> bool:
    if not directory.is_dir():
        return False
    for tf in directory.glob("*.tf"):
        try:
            parsed = hcl2.loads(tf.read_text())
        except Exception:
            continue
        for entry in parsed.get("provider", []):
            if name in {unquote(k) for k in entry}:
                return True
    return False


def read_locals(directory: Path, repo: Path) -> dict[str, tuple[Any, str]]:
    """local name -> (value, repo-relative file)."""
    out: dict[str, tuple[Any, str]] = {}
    if not directory.is_dir():
        return out
    for tf in sorted(directory.glob("*.tf")):
        rel = tf.relative_to(repo).as_posix()
        try:
            parsed = hcl2.loads(tf.read_text())
        except Exception as e:
            raise TerraformParseError(rel, str(e).splitlines()[0] if str(e) else type(e).__name__) from None
        for entry in parsed.get("locals", []):
            for name, value in entry.items():
                if not name.startswith("__"):
                    out[name] = (value, rel)
    return out
