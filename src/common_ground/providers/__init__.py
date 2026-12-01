"""One module per cloud, each exposing the same functions."""

from types import ModuleType

from common_ground.config import Provider
from common_ground.providers import aws, gcp

_BY_PROVIDER: dict[Provider, ModuleType] = {Provider.GCP: gcp, Provider.AWS: aws}


def get(provider: Provider) -> ModuleType:
    return _BY_PROVIDER[provider]
