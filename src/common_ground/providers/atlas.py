"""MongoDB on Atlas: the same on GCP and AWS, Atlas runs the cluster inside the chosen cloud.

Terraform talks to Atlas with its own provider (`mongodbatlas`), next to google or aws.
"""

from __future__ import annotations

import re

from common_ground.concepts import Kind, Node, SourceRef
from common_ground.terraform import Resource, block, unquote

CLUSTER = "mongodbatlas_advanced_cluster"
INSTANCE = {"small": "M10", "medium": "M30", "large": "M50"}

# Atlas names GCP regions its own way; AWS regions are just upper-cased (eu-west-1 -> EU_WEST_1).
_GCP_REGIONS = {
    "europe-west1": "WESTERN_EUROPE", "europe-west2": "EUROPE_WEST_2", "europe-west3": "EUROPE_WEST_3",
    "europe-west4": "EUROPE_WEST_4", "europe-north1": "EUROPE_NORTH_1", "us-central1": "CENTRAL_US",
    "us-east1": "EASTERN_US", "us-east4": "US_EAST_4", "us-west1": "WESTERN_US",
    "asia-east1": "EASTERN_ASIA_PACIFIC", "asia-northeast1": "NORTHEASTERN_ASIA_PACIFIC",
    "asia-southeast1": "SOUTHEASTERN_ASIA_PACIFIC", "australia-southeast1": "AUSTRALIA_SOUTHEAST_1",
}


def region_name(cloud: str, region: str) -> str:
    if cloud == "GCP" and region in _GCP_REGIONS:
        return _GCP_REGIONS[region]
    return region.upper().replace("-", "_")


def _size(instance: str) -> str:
    m = re.match(r"M(\d+)", instance)
    tier = int(m.group(1)) if m else 0
    return "small" if tier <= 20 else "medium" if tier <= 40 else "large"


def _instance(r: Resource) -> str:
    specs = block(r.body, "replication_specs", "region_configs", "electable_specs")
    return unquote(specs.get("instance_size", '""'))


def nodes(resources: list[Resource]) -> list[Node]:
    return [Node.create(Kind.DATABASE, r.label, {"engine": "mongodb", "size": _size(_instance(r))},
                        [SourceRef(r.path, r.address)])
            for r in resources if r.type == CLUSTER]


def connection_ref(name: str) -> str:
    return f"{CLUSTER}.{name}.connection_strings[0].standard_srv"


def render(name: str, size: str, cloud: str, region: str) -> str:
    return f'''\
# MongoDB on Atlas, running in {cloud}. Needs MONGODB_ATLAS_PUBLIC_KEY / MONGODB_ATLAS_PRIVATE_KEY to apply.
resource "{CLUSTER}" "{name}" {{
  project_id   = var.atlas_project_id
  name         = "{name}"
  cluster_type = "REPLICASET"

  replication_specs {{
    region_configs {{
      provider_name = "{cloud}"
      region_name   = "{region_name(cloud, region)}"
      priority      = 7

      electable_specs {{
        instance_size = "{INSTANCE[size]}"
        node_count    = 3
      }}
    }}
  }}
}}
'''


def patch_size(doc, name: str, size: str):
    path = ("resource", CLUSTER, name, "replication_specs", "region_configs", "electable_specs")
    return doc.set_attribute(path, "instance_size", f'"{INSTANCE[size]}"')


PROVIDER_FILE = "atlas.tf"
REQUIRED = '''{
      source  = "mongodb/mongodbatlas"
      version = "~> 1.26"
    }'''

_PROVIDER = '''\
# MongoDB Atlas runs the MongoDB clusters, inside your cloud.
# API keys: MONGODB_ATLAS_PUBLIC_KEY / MONGODB_ATLAS_PRIVATE_KEY.
provider "mongodbatlas" {}

variable "atlas_project_id" {
  type        = string
  description = "MongoDB Atlas project id"
}
'''


def render_provider(with_requirement: bool) -> str:
    """atlas.tf. Terraform takes one required_providers block per module: when the repo
    already has one, Atlas is added to it instead (see `require`)."""
    if not with_requirement:
        return _PROVIDER
    return f'''\
terraform {{
  required_providers {{
    mongodbatlas = {REQUIRED}
  }}
}}

{_PROVIDER}'''


def require(doc):
    return doc.set_attribute(("terraform", "required_providers"), "mongodbatlas", REQUIRED)


def unrequire(doc):
    return doc.remove_attribute(("terraform", "required_providers"), "mongodbatlas")
