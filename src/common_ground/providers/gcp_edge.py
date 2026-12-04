"""GCP edge: Gateway = external HTTPS load balancer (+ Cloud CDN), Domain = Cloud DNS zone.

The gateway's file is written whole from its state (routes, CDN, the names pointing at it), so an
edit re-renders it; edits.py refuses when the file no longer reads as what Common Ground wrote.
"""

from __future__ import annotations

import json
import re

from common_ground.concepts import ConceptGraph, Kind, Node, Relation, RelationKind, SourceRef
from common_ground.providers.common import GatewayState
from common_ground.terraform import Resource, unquote

SERVICE = "google_cloud_run_v2_service"
SITE_BUCKET = "google_storage_bucket"

ADDRESS = "google_compute_global_address"
NEG = "google_compute_region_network_endpoint_group"
BACKEND_SERVICE = "google_compute_backend_service"
BACKEND_BUCKET = "google_compute_backend_bucket"
URL_MAP = "google_compute_url_map"
CERTIFICATE = "google_compute_managed_ssl_certificate"
HTTP_PROXY = "google_compute_target_http_proxy"
HTTPS_PROXY = "google_compute_target_https_proxy"
FORWARDING_RULE = "google_compute_global_forwarding_rule"
ZONE = "google_dns_managed_zone"
RECORD = "google_dns_record_set"

GATEWAY = ADDRESS  # the gateway concept is read from its address
DOMAIN = ZONE


def gateway_file(name: str) -> str:
    return f"{name}_gateway.tf"


def domain_file(name: str) -> str:
    return f"{name}_domain.tf"


def _labels(r: Resource) -> dict[str, str]:
    raw = r.body.get("labels", {})
    return {unquote(k): unquote(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def _ref(text: object, rtype: str) -> str | None:
    m = re.search(rf"{rtype}\.([\w-]+)\.", json.dumps(text))
    return m.group(1) if m else None


# ---- reading ---------------------------------------------------------------------------

def add_edge(graph: ConceptGraph, resources: list[Resource]) -> None:
    by_key = {(r.type, r.label): r for r in resources}
    for r in resources:
        if r.type == ADDRESS and _labels(r).get("common-ground") == "gateway":
            graph.add(Node.create(Kind.GATEWAY, r.label, {"cdn": _labels(r).get("cdn") == "on"}, [SourceRef(r.path, r.address)]))
        if r.type == ZONE:
            graph.add(Node.create(Kind.DOMAIN, r.label, {"dns_name": unquote(r.body.get("dns_name", '""')).rstrip(".")},
                                  [SourceRef(r.path, r.address)]))

    def target(backend: str | None) -> str | None:
        """The app or site a backend (a reference like 'google_compute_backend_service.x.id') sends to."""
        if backend is None:
            return None
        if (name := _ref(backend, BACKEND_SERVICE)) and (b := by_key.get((BACKEND_SERVICE, name))):
            neg = by_key.get((NEG, _ref(b.body.get("backend", []), NEG) or ""))
            service = neg and _ref(neg.body.get("cloud_run", []), SERVICE)
            return f"{Kind.SERVICE}:{service}" if service else None
        if (name := _ref(backend, BACKEND_BUCKET)) and (b := by_key.get((BACKEND_BUCKET, name))):
            bucket = _ref(b.body.get("bucket_name", ""), SITE_BUCKET)
            return f"{Kind.STATIC_SITE}:{bucket}" if bucket else None
        return None

    for gw in [n for n in graph.nodes_at(1) if n.kind is Kind.GATEWAY]:
        url_map = by_key.get((URL_MAP, gw.name))
        if url_map is None:
            continue
        routes = {target(url_map.body.get("default_service")): "/"}
        for matcher in url_map.body.get("path_matcher", []):
            for rule in matcher.get("path_rule", []):
                paths = [unquote(p) for p in rule.get("paths", [])]
                routes[target(rule.get("service"))] = paths[0] if paths else "/"
        for t, path in sorted(routes.items(), key=lambda kv: kv[1]):
            if t and graph.has(t):
                graph.link(Relation(RelationKind.ROUTE, gw.id, t, {"path": path}))

    for r in resources:
        if r.type != RECORD:
            continue
        domain, gateway = _ref(r.body.get("managed_zone", ""), ZONE), _ref(r.body.get("rrdatas", []), ADDRESS)
        if domain and gateway and graph.has(f"{Kind.DOMAIN}:{domain}") and graph.has(f"{Kind.GATEWAY}:{gateway}"):
            graph.link(Relation(RelationKind.RECORD, f"{Kind.DOMAIN}:{domain}", f"{Kind.GATEWAY}:{gateway}",
                                {"host": unquote(r.body.get("name", '""')).rstrip(".")}))


# ---- the gateway, written whole -----------------------------------------------------------

def _backend(gateway: str, kind: str, target: str) -> str:
    return f"{BACKEND_SERVICE if kind == Kind.SERVICE else BACKEND_BUCKET}.{gateway}_{target}.id"


def _render_backend(gateway: str, kind: str, target: str, cdn: str, region: str) -> str:
    label, name = f"{gateway}_{target}", f"{gateway}-{target}"
    if kind == Kind.STATIC_SITE:
        return f'''\
resource "{BACKEND_BUCKET}" "{label}" {{
  name        = "{name}"
  bucket_name = {SITE_BUCKET}.{target}.name
  enable_cdn  = {cdn}
}}
'''
    return f'''\
resource "{NEG}" "{label}" {{
  name                  = "{name}"
  region                = "{region}"
  network_endpoint_type = "SERVERLESS"

  cloud_run {{
    service = {SERVICE}.{target}.name
  }}
}}

resource "{BACKEND_SERVICE}" "{label}" {{
  name                  = "{name}"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  enable_cdn            = {cdn}

  backend {{
    group = {NEG}.{label}.id
  }}
}}
'''


def render_gateway(state: GatewayState, region: str) -> str:
    n = state.name
    cdn = "true" if state.cdn else "false"
    parts = [f'''\
# Gateway: one public address in front of your apps and sites.
# Common Ground writes this file whole from the canvas: change it there, not here.
resource "{ADDRESS}" "{n}" {{
  name   = "{n}"
  labels = {{ "common-ground" = "gateway", cdn = "{"on" if state.cdn else "off"}" }}
}}
''']
    if not state.routes:
        return "\n".join(parts)
    routes = sorted(state.routes)
    parts += [_render_backend(n, kind, target, cdn, region) for _, kind, target in routes]
    default = next(_backend(n, kind, target) for path, kind, target in routes if path == "/")
    rules = "".join(f'''
    path_rule {{
      paths   = ["{path}", "{path}/*"]
      service = {_backend(n, kind, target)}
    }}
''' for path, kind, target in routes if path != "/")
    matcher = f'''
  host_rule {{
    hosts        = ["*"]
    path_matcher = "routes"
  }}

  path_matcher {{
    name            = "routes"
    default_service = {default}
{rules}  }}
''' if rules else ""
    parts.append(f'''\
resource "{URL_MAP}" "{n}" {{
  name            = "{n}"
  default_service = {default}
{matcher}}}
''')
    if state.hosts:
        domains = ", ".join(f'"{h}"' for h in sorted(state.hosts))
        parts.append(f'''\
# A certificate Google manages for the names that point here: HTTPS.
resource "{CERTIFICATE}" "{n}" {{
  name = "{n}"

  managed {{
    domains = [{domains}]
  }}
}}
''')
        parts.append(f'''\
resource "{HTTPS_PROXY}" "{n}" {{
  name             = "{n}"
  url_map          = {URL_MAP}.{n}.id
  ssl_certificates = [{CERTIFICATE}.{n}.id]
}}
''')
    else:
        parts.append(f'''\
resource "{HTTP_PROXY}" "{n}" {{
  name    = "{n}"
  url_map = {URL_MAP}.{n}.id
}}
''')
    proxy = HTTPS_PROXY if state.hosts else HTTP_PROXY
    parts.append(f'''\
resource "{FORWARDING_RULE}" "{n}" {{
  name                  = "{n}"
  target                = {proxy}.{n}.id
  ip_address            = {ADDRESS}.{n}.id
  port_range            = "{443 if state.hosts else 80}"
  load_balancing_scheme = "EXTERNAL_MANAGED"
}}
''')
    return "\n".join(parts)


# ---- domains -------------------------------------------------------------------------------

def render_domain(name: str, dns_name: str) -> str:
    return f'''\
# Domain {dns_name}: its DNS lives in Cloud DNS. Point your registrar at this zone's name servers.
resource "{ZONE}" "{name}" {{
  name     = "{name}"
  dns_name = "{dns_name}."
}}
'''


def _record_label(domain: str, gateway: str) -> str:
    return f"{domain}_{gateway}"


def render_record(domain: str, gateway: str, host: str) -> str:
    return f'''\
resource "{RECORD}" "{_record_label(domain, gateway)}" {{
  managed_zone = {ZONE}.{domain}.name
  name         = "{host}."
  type         = "A"
  ttl          = 300
  rrdatas      = [{ADDRESS}.{gateway}.address]
}}
'''


def remove_record(doc, domain: str, gateway: str):
    key = ("resource", RECORD, _record_label(domain, gateway))
    return doc.remove_block(key) if doc.has_block(key) else doc


def remove_domain(doc, name: str):
    return doc.remove_block(("resource", ZONE, name))
