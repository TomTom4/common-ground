"""Everything Common Ground generates must pass `terraform validate` against the real provider schemas.

Opt-in (`terraform init` downloads the providers): CG_TF_VALIDATE=1 uv run pytest tests/test_terraform_validate.py
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from common_ground.config import CONFIG_FILE
from common_ground.edits import (AddBucket, AddCache, AddDatabase, AddQueue, AddService, AddStaticSite, AddWorker, AddJob, Call, Link,
                                 LinkBucket, LinkCache, LinkQueue, UseThirdParty, AddTopic, LinkTopic, AddGateway, Route, AddDomain,
                                 PointDomain, AddApiGateway, SetStack, apply)

pytestmark = pytest.mark.skipif(
    not (os.environ.get("CG_TF_VALIDATE") and shutil.which("terraform")),
    reason="set CG_TF_VALIDATE=1 (needs terraform and network)",
)


def terraform(repo: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "TF_PLUGIN_CACHE_DIR": str(Path.home() / ".terraform.d" / "plugin-cache")}
    Path(env["TF_PLUGIN_CACHE_DIR"]).mkdir(parents=True, exist_ok=True)
    return subprocess.run(["terraform", *args, "-no-color"], cwd=repo / "infra", env=env, capture_output=True, text=True)


@pytest.mark.parametrize("provider", ["gcp", "aws"])
def test_every_concept_validates(provider, tmp_path):
    (tmp_path / CONFIG_FILE).write_text(f'provider = "{provider}"\n')
    for edit in [
        AddService("api", framework="fastapi", exposure="public"),
        AddService("mailer", framework="fastapi"),
        AddStaticSite("web", framework="react"),
        AddDatabase("main", engine="postgres", size="small"),
        AddDatabase("events", engine="mongodb", size="small"),
        AddCache("hot"),
        AddBucket("uploads"),
        AddQueue("jobs"),
        Call("static_site:web", "service:api"),
        Call("service:api", "service:mailer"),
        Link("api", "main"),
        Link("api", "events", access="ro"),
        LinkCache("api", "hot"),
        LinkBucket("api", "uploads", access="ro"),
        LinkQueue("api", "jobs", mode="send"),
        LinkQueue("mailer", "jobs", mode="receive"),
        UseThirdParty("mailer", "sendgrid"),
        AddWorker("indexer", instances=2),
        LinkQueue("indexer", "jobs", mode="receive"),
        LinkCache("indexer", "hot"),
        LinkBucket("indexer", "uploads", access="rw"),
        Call("worker:indexer", "service:api"),
        AddJob("report", schedule="0 3 * * 1"),
        Link("report", "main", access="ro"),
        LinkBucket("report", "uploads", access="rw"),
        LinkQueue("report", "jobs", mode="send"),
        LinkCache("report", "hot"),
        UseThirdParty("report", "stripe"),
        Call("job:report", "service:api"),
        AddJob("cleanup"),
        AddTopic("orders"),
        LinkTopic("api", "orders", mode="publish"),
        LinkTopic("mailer", "orders", mode="subscribe"),
        LinkTopic("indexer", "orders", mode="subscribe"),
        LinkTopic("report", "orders", mode="publish"),
        LinkTopic("api", "orders", mode="subscribe"),  # publishes and reads its own topic
    ] + ([  # the edge: GCP only for now
        AddGateway("front", cdn=True),
        Route("front", "static_site:web"),
        Route("front", "service:api", path="/api"),
        Route("front", "service:mailer", path="/mail/hooks"),
        AddDomain("shop", dns_name="example.com"),
        PointDomain("shop", "front", subdomain="www"),
        AddGateway("plain"),  # no route yet, no name: just its address
        AddApiGateway("public-api", quota=600),
        Route("public-api", "service:api", path="/orders"),
        Route("public-api", "service:mailer", path="/mail"),
        AddApiGateway("open-api", keys=False),
        Route("open-api", "service:api", path="/"),
        AddApiGateway("empty-api"),
    ] if provider == "gcp" else []):
        apply(tmp_path, edit)
    init = terraform(tmp_path, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stdout + init.stderr
    result = terraform(tmp_path, "validate")
    assert result.returncode == 0, result.stdout + result.stderr
