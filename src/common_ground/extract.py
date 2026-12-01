"""Code → concept graph, for the provider set in common-ground.toml."""

from __future__ import annotations

from pathlib import Path

from common_ground.concepts import ConceptGraph
from common_ground import providers
from common_ground.config import load
from common_ground.terraform import TerraformParseError, read_dir, read_locals


class ExtractError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def extract(repo: Path) -> ConceptGraph:
    config = load(repo)
    infra = repo / config.paths.infra
    try:
        resources = read_dir(infra, repo)
        locals_ = read_locals(infra, repo)
    except TerraformParseError as e:
        raise ExtractError("TERRAFORM_PARSE_ERROR", str(e)) from None
    return providers.get(config.provider).to_graph(resources, locals_, repo, config)
