"""Project settings in `common-ground.toml`.

The concept model doesn't depend on any cloud; the provider chosen here only
selects which adapter translates concepts to Terraform.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

CONFIG_FILE = "common-ground.toml"


class Provider(StrEnum):
    GCP = "gcp"
    AWS = "aws"


DEFAULT_REGION: dict[Provider, str] = {
    Provider.GCP: "europe-west1",
    Provider.AWS: "eu-west-1",
}


class ConfigError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Config:
    provider: Provider
    region: str


class Ask(Protocol):
    def __call__(self, question: str, choices: list[str], default: str | None = None) -> str: ...


def _read_raw(repo: Path) -> dict[str, Any]:
    path = repo / CONFIG_FILE
    if not path.exists():
        raise ConfigError("CONFIG_NOT_FOUND", f"{path} not found. Run `common-ground init`.")
    try:
        return tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        raise ConfigError("INVALID_CONFIG", f"{path}: {e}") from None


def _parse_provider(value: str) -> Provider:
    try:
        return Provider(value)
    except ValueError:
        allowed = ", ".join(p.value for p in Provider)
        raise ConfigError("UNKNOWN_PROVIDER", f"unknown provider {value!r}; use one of: {allowed}") from None


def _from_raw(raw: dict[str, Any]) -> Config:
    if "provider" not in raw:
        raise ConfigError("PROVIDER_NOT_SET", "no provider set. Run `common-ground init`.")
    provider = _parse_provider(raw["provider"])
    return Config(provider=provider, region=raw.get("region") or DEFAULT_REGION[provider])


def load(repo: Path) -> Config:
    return _from_raw(_read_raw(repo))


def _write(repo: Path, raw: dict[str, Any]) -> None:
    lines = [f"{key} = {_toml_str(value)}" for key, value in raw.items()]
    (repo / CONFIG_FILE).write_text("\n".join(lines) + "\n")


def _toml_str(value: str) -> str:
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def init(repo: Path, ask: Ask) -> Config:
    """Load the config, asking only for what is missing, then save it."""
    try:
        raw = _read_raw(repo)
    except ConfigError as e:
        if e.code != "CONFIG_NOT_FOUND":
            raise
        raw = {}

    if "provider" in raw:
        return _from_raw(raw)

    choices = [p.value for p in Provider]
    while True:
        answer = ask("Which cloud provider?", choices).strip().lower()
        if answer in choices:
            provider = Provider(answer)
            break

    region = raw.get("region")
    if not region:
        default = DEFAULT_REGION[provider]
        region = ask("Which region?", [], default).strip() or default

    _write(repo, {**raw, "provider": provider.value, "region": region})
    return load(repo)
