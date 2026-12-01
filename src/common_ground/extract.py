"""Code → concept graph, for the provider set in common-ground.toml."""

from __future__ import annotations

from pathlib import Path

from common_ground.concepts import ConceptGraph
from common_ground.config import Provider, load
from common_ground.providers import gcp
from common_ground.terraform import TerraformParseError, read_dir


class ExtractError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def extract(repo: Path) -> ConceptGraph:
    config = load(repo)
    if config.provider is not Provider.GCP:
        raise ExtractError("PROVIDER_NOT_IMPLEMENTED", f"{config.provider} support arrives in step 6")
    try:
        resources = read_dir(repo / config.paths.infra, repo)
    except TerraformParseError as e:
        raise ExtractError("TERRAFORM_PARSE_ERROR", str(e)) from None
    return gcp.to_graph(resources, repo, config)
