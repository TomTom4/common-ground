"""Detect a service's stack from its own folder (code is the source of truth)."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

FRAMEWORKS = ("fastapi", "django")


def detect_framework(service_dir: Path) -> str:
    pyproject = service_dir / "pyproject.toml"
    if not pyproject.exists():
        return "unknown"
    try:
        deps = tomllib.loads(pyproject.read_text()).get("project", {}).get("dependencies", [])
    except tomllib.TOMLDecodeError:
        return "unknown"
    names = {re.split(r"[\s\[<>=!~;]", d, maxsplit=1)[0].lower() for d in deps}
    for framework in FRAMEWORKS:
        if framework in names:
            return framework
    return "unknown"


def _deps(service_dir: Path) -> set[str]:
    pyproject = service_dir / "pyproject.toml"
    if not pyproject.exists():
        return set()
    try:
        deps = tomllib.loads(pyproject.read_text()).get("project", {}).get("dependencies", [])
    except tomllib.TOMLDecodeError:
        return set()
    return {re.split(r"[\s\[<>=!~;]", d, maxsplit=1)[0].lower() for d in deps}


def detect_ui(service_dir: Path) -> str:
    """'ssr' when the service renders HTML itself (server-side or hybrid), else 'none'."""
    deps = _deps(service_dir)
    if "jinja2" in deps:
        return "ssr"
    if "django" in deps and any(p.is_dir() for p in service_dir.rglob("templates")):
        return "ssr"
    return "none"


SITE_FRAMEWORKS = {"react": "react", "vue": "vue", "svelte": "svelte", "@angular/core": "angular"}


def detect_site_framework(site_dir: Path) -> str:
    package = site_dir / "package.json"
    if package.exists():
        try:
            data = json.loads(package.read_text())
        except json.JSONDecodeError:
            return "vanilla"
        deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
        for dep, name in SITE_FRAMEWORKS.items():
            if dep in deps:
                return name
        return "vanilla"  # a bundler, no UI framework
    return "vanilla" if (site_dir / "index.html").exists() else "unknown"
