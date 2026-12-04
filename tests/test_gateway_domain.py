"""Order 4: a Gateway (one public address that routes paths to apps and sites, with a CDN switch)
and a Domain (DNS) whose names point at gateways. GCP only for now: other clouds refuse them."""

from pathlib import Path

import pytest

from common_ground.config import CONFIG_FILE
from common_ground.edits import (AddDomain, AddGateway, AddService, AddStaticSite, EditError, PointDomain, Remove,
                                 Route, SetStack, UnpointDomain, Unroute, apply)
from common_ground.extract import extract

from test_edits_providers import fmt_clean, infra_text, relations


@pytest.fixture
def gcp(tmp_path: Path) -> Path:
    (tmp_path / CONFIG_FILE).write_text('provider = "gcp"\n')
    return tmp_path


def refused(repo, edit) -> str:
    with pytest.raises(EditError) as e:
        apply(repo, edit)
    return e.value.code


def ingress(repo, service="api"):
    text = (repo / "infra" / f"{service}.tf").read_text()
    return text.split("ingress", 1)[1].split('"')[1]


def test_gateway_and_domain_scenario(gcp):
    apply(gcp, AddService("api", framework="fastapi"))  # internal
    apply(gcp, AddStaticSite("web", framework="react"))
    apply(gcp, AddGateway("front"))
    node = extract(gcp).get("gateway:front")
    assert node.props == {"cdn": False}
    assert node.source_refs[0].address == "google_compute_global_address.front"
    fmt_clean(gcp)

    # the first route is the default one: every path not routed elsewhere
    assert refused(gcp, Route("front", "service:api", path="/api")) == "DEFAULT_ROUTE_NEEDED"
    apply(gcp, Route("front", "static_site:web"))
    apply(gcp, Route("front", "service:api", path="/api"))
    rels = relations(gcp)
    assert rels[("route", "gateway:front", "static_site:web")] == {"path": "/"}
    assert rels[("route", "gateway:front", "service:api")] == {"path": "/api"}
    assert extract(gcp).get("service:api").props["exposure"] == "internal"  # behind the gateway, still not public
    assert ingress(gcp) == "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"  # but the load balancer may reach it
    fmt_clean(gcp)

    apply(gcp, SetStack("gateway:front", {"cdn": True}))
    assert extract(gcp).get("gateway:front").props == {"cdn": True}
    assert "enable_cdn            = true" in infra_text(gcp) and "enable_cdn  = true" in infra_text(gcp)

    apply(gcp, AddDomain("shop", dns_name="example.com"))
    assert extract(gcp).get("domain:shop").props == {"dns_name": "example.com"}
    apply(gcp, PointDomain("shop", "front", subdomain="www"))
    assert relations(gcp)[("record", "domain:shop", "gateway:front")] == {"host": "www.example.com"}
    text = infra_text(gcp)
    assert 'domains = ["www.example.com"]' in text  # a managed certificate: HTTPS
    assert "google_compute_target_https_proxy" in text and "google_compute_target_http_proxy" not in text
    fmt_clean(gcp)

    apply(gcp, PointDomain("shop", "front", subdomain=""))  # pointing again changes the name: here, the apex
    assert relations(gcp)[("record", "domain:shop", "gateway:front")] == {"host": "example.com"}

    assert refused(gcp, Remove("gateway:front")) == "IN_USE"  # a name points at it
    assert refused(gcp, Remove("service:api")) == "IN_USE"  # the gateway routes to it
    apply(gcp, UnpointDomain("shop", "front"))
    assert "google_compute_target_http_proxy" in infra_text(gcp)  # no name, no certificate: plain HTTP

    assert refused(gcp, Unroute("front", "static_site:web")) == "DEFAULT_ROUTE_NEEDED"  # /api still needs a default
    apply(gcp, Unroute("front", "service:api"))
    assert ingress(gcp) == "INGRESS_TRAFFIC_INTERNAL_ONLY"
    apply(gcp, Remove("domain:shop"))
    apply(gcp, Remove("gateway:front"))  # its last route goes with it
    for node_id in ("static_site:web", "service:api"):
        apply(gcp, Remove(node_id))
    assert sorted(p.name for p in (gcp / "infra").iterdir()) == ["providers.tf"]


def test_removing_a_gateway_takes_its_routes_with_it(gcp):
    apply(gcp, AddService("api", framework="fastapi"))
    apply(gcp, AddGateway("front", cdn=True))
    apply(gcp, Route("front", "service:api"))
    apply(gcp, Remove("gateway:front"))
    assert relations(gcp) == {}
    assert ingress(gcp) == "INGRESS_TRAFFIC_INTERNAL_ONLY"


def test_a_public_service_stays_public_behind_a_gateway(gcp):
    apply(gcp, AddService("api", framework="fastapi", exposure="public"))
    apply(gcp, AddGateway("front"))
    apply(gcp, Route("front", "service:api"))
    assert ingress(gcp) == "INGRESS_TRAFFIC_ALL"
    apply(gcp, SetStack("service:api", {"exposure": "internal"}))  # now reachable only through the gateway
    assert ingress(gcp) == "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"


@pytest.mark.parametrize("edit, code", [
    (AddGateway("Bad Name"), "INVALID_NAME"),
    (AddDomain("shop2", dns_name="localhost"), "INVALID_VALUE"),  # a domain has at least two labels
    (AddDomain("shop2", dns_name="Example.com"), "INVALID_VALUE"),
    (Route("front", "service:api", path="api"), "INVALID_VALUE"),  # starts with /
    (Route("front", "service:api", path="/api/"), "INVALID_VALUE"),
    (Route("front", "database:x"), "INVALID_VALUE"),  # only apps with a URL and sites
    (Route("front", "service:ghost"), "UNKNOWN_NODE"),
    (Route("ghost", "service:api"), "UNKNOWN_NODE"),
    (Unroute("front", "service:api"), "NOT_LINKED"),
    (PointDomain("shop", "front", subdomain="-bad"), "INVALID_VALUE"),
    (UnpointDomain("shop", "front"), "NOT_LINKED"),
    (SetStack("domain:shop", {"dns_name": "other.com"}), "IMMUTABLE"),
])
def test_refusals(gcp, edit, code):
    apply(gcp, AddService("api", framework="fastapi"))
    apply(gcp, AddGateway("front"))
    apply(gcp, AddDomain("shop", dns_name="example.com"))
    assert refused(gcp, edit) == code


def test_a_path_routes_to_one_place(gcp):
    apply(gcp, AddService("api", framework="fastapi"))
    apply(gcp, AddService("admin", framework="fastapi"))
    apply(gcp, AddGateway("front"))
    apply(gcp, Route("front", "service:api"))
    assert refused(gcp, Route("front", "service:admin", path="/")) == "ALREADY_EXISTS"
    apply(gcp, Route("front", "service:admin", path="/admin"))
    apply(gcp, Route("front", "service:admin", path="/back-office"))  # routing again changes the path
    assert relations(gcp)[("route", "gateway:front", "service:admin")] == {"path": "/back-office"}


def test_a_hand_edited_gateway_file_is_not_rewritten(gcp):
    apply(gcp, AddService("api", framework="fastapi"))
    apply(gcp, AddGateway("front"))
    path = gcp / "infra" / "front_gateway.tf"
    path.write_text(path.read_text() + "\n# my own note\n")
    assert refused(gcp, Route("front", "service:api")) == "UNSUPPORTED_LAYOUT"


@pytest.mark.parametrize("edit", [AddGateway("front"), AddDomain("shop", dns_name="example.com")])
def test_other_clouds_refuse_them_for_now(tmp_path, edit):
    (tmp_path / CONFIG_FILE).write_text('provider = "aws"\n')
    assert refused(tmp_path, edit) == "UNSUPPORTED_PROVIDER"


# ---- API gateway (keys, quotas) ---------------------------------------------------------

from common_ground.edits import AddApiGateway  # noqa: E402


def labels(repo, service="api"):
    text = (repo / "infra" / f"{service}.tf").read_text()
    return '"common-ground-exposure" = "internal"' in text


def test_api_gateway_scenario(gcp):
    apply(gcp, AddService("api", framework="fastapi"))  # internal
    apply(gcp, AddService("shop", framework="fastapi", exposure="public"))
    apply(gcp, AddApiGateway("public-api"))
    node = extract(gcp).get("api_gateway:public-api")
    assert node.props == {"keys": True, "quota": 0}  # an API gateway asks for keys unless told not to
    assert node.source_refs[0].address == "google_api_gateway_api.public-api"
    text = infra_text(gcp)
    assert 'provider "google-beta"' in text and 'source  = "hashicorp/google-beta"' in text  # API Gateway is beta-only
    fmt_clean(gcp)

    apply(gcp, Route("public-api", "service:api", path="/orders"))
    apply(gcp, Route("public-api", "service:shop", path="/shop"))
    rels = relations(gcp)
    assert rels[("route", "api_gateway:public-api", "service:api")] == {"path": "/orders"}
    assert rels[("route", "api_gateway:public-api", "service:shop")] == {"path": "/shop"}
    # the API gateway calls from outside the network: the internal service opens its ingress, but only the
    # gateway's service account may call it, and it still reads as internal
    assert extract(gcp).get("service:api").props["exposure"] == "internal"
    assert ingress(gcp) == "INGRESS_TRAFFIC_ALL" and labels(gcp)
    assert "roles/run.invoker" in infra_text(gcp)
    fmt_clean(gcp)

    apply(gcp, SetStack("api_gateway:public-api", {"quota": 600}))
    assert extract(gcp).get("api_gateway:public-api").props == {"keys": True, "quota": 600}
    assert "STANDARD = local.public-api_api_quota" in infra_text(gcp)
    assert refused(gcp, SetStack("api_gateway:public-api", {"keys": False})) == "INVALID_VALUE"  # a quota counts per key
    apply(gcp, SetStack("api_gateway:public-api", {"keys": False, "quota": 0}))
    assert extract(gcp).get("api_gateway:public-api").props == {"keys": False, "quota": 0}
    fmt_clean(gcp)

    assert refused(gcp, Remove("service:api")) == "IN_USE"
    apply(gcp, Unroute("public-api", "service:api"))
    assert ingress(gcp) == "INGRESS_TRAFFIC_INTERNAL_ONLY" and not labels(gcp)
    apply(gcp, Remove("api_gateway:public-api"))  # its routes go with it
    assert relations(gcp) == {}
    text = infra_text(gcp)
    assert "google-beta" not in text  # the last API gateway takes the beta provider with it
    for node_id in ("service:api", "service:shop"):
        apply(gcp, Remove(node_id))
    assert sorted(p.name for p in (gcp / "infra").iterdir()) == ["providers.tf"]


@pytest.mark.parametrize("edit, code", [
    (AddApiGateway("Bad Name"), "INVALID_NAME"),
    (AddApiGateway("front"), "ALREADY_EXISTS"),  # gateways and API gateways share names
    (AddApiGateway("api2", quota=10, keys=False), "INVALID_VALUE"),
    (AddApiGateway("api2", quota=-1), "INVALID_VALUE"),
    (Route("pub", "static_site:web"), "INVALID_VALUE"),  # an API gateway fronts services only
    (Route("pub", "service:api", path="/v1/"), "INVALID_VALUE"),
    (PointDomain("shop", "pub"), "UNKNOWN_NODE"),  # a name points at a gateway, not (yet) an API gateway
])
def test_api_gateway_refusals(gcp, edit, code):
    apply(gcp, AddService("api", framework="fastapi"))
    apply(gcp, AddStaticSite("web", framework="react"))
    apply(gcp, AddGateway("front"))
    apply(gcp, AddApiGateway("pub"))
    apply(gcp, AddDomain("shop", dns_name="example.com"))
    assert refused(gcp, edit) == code


def test_an_api_gateway_path_routes_to_one_service(gcp):
    apply(gcp, AddService("api", framework="fastapi"))
    apply(gcp, AddService("admin", framework="fastapi"))
    apply(gcp, AddApiGateway("pub"))
    apply(gcp, Route("pub", "service:api", path="/v1"))
    assert refused(gcp, Route("pub", "service:admin", path="/v1")) == "ALREADY_EXISTS"


def test_aws_refuses_api_gateways_for_now(tmp_path):
    (tmp_path / CONFIG_FILE).write_text('provider = "aws"\n')
    assert refused(tmp_path, AddApiGateway("pub")) == "UNSUPPORTED_PROVIDER"
