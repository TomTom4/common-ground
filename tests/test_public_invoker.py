"""Bug: Common Ground never let anyone invoke a Cloud Run service, so a public service answered browsers
with 403, and so did every service behind a Gateway (the load balancer doesn't sign its requests).

A service anyone may reach (public, or behind a Gateway) gets `allUsers` as invoker; its ingress still
limits where traffic comes from. Internal services, and services behind an API gateway only (it signs its
calls with its own account), don't."""

from pathlib import Path

import pytest

from common_ground.config import CONFIG_FILE
from common_ground.edits import AddApiGateway, AddGateway, AddService, Remove, Route, SetStack, Unroute, apply

from test_edits_providers import fmt_clean


@pytest.fixture
def gcp(tmp_path: Path) -> Path:
    (tmp_path / CONFIG_FILE).write_text('provider = "gcp"\n')
    return tmp_path


def open_to_all(repo: Path, service: str = "api") -> bool:
    text = (repo / "infra" / f"{service}.tf").read_text()
    return f'resource "google_cloud_run_v2_service_iam_member" "{service}_public"' in text and '"allUsers"' in text


def test_a_public_service_can_be_called_by_anyone(gcp):
    apply(gcp, AddService("api", framework="fastapi", exposure="public"))
    assert open_to_all(gcp)
    fmt_clean(gcp)
    apply(gcp, SetStack("service:api", {"exposure": "internal"}))
    assert not open_to_all(gcp)
    apply(gcp, SetStack("service:api", {"exposure": "public"}))
    assert open_to_all(gcp)
    apply(gcp, Remove("service:api"))  # the grant goes with it
    assert sorted(p.name for p in (gcp / "infra").iterdir()) == ["providers.tf"]


def test_an_internal_service_cannot(gcp):
    apply(gcp, AddService("api", framework="fastapi"))
    assert not open_to_all(gcp)


def test_behind_a_gateway_the_load_balancer_can_call_it(gcp):
    apply(gcp, AddService("api", framework="fastapi"))
    apply(gcp, AddGateway("front"))
    apply(gcp, Route("front", "service:api"))
    assert open_to_all(gcp)  # the ingress lets only the load balancer in
    fmt_clean(gcp)
    apply(gcp, Unroute("front", "service:api"))
    assert not open_to_all(gcp)


def test_behind_an_api_gateway_only_the_gateway_can(gcp):
    apply(gcp, AddService("api", framework="fastapi"))
    apply(gcp, AddApiGateway("pub"))
    apply(gcp, Route("pub", "service:api", path="/v1"))
    assert not open_to_all(gcp)
