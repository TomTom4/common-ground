"""The same concept edits on every cloud must give the same concepts."""

import shutil
import subprocess
from pathlib import Path

import pytest

from common_ground.config import CONFIG_FILE
from common_ground.edits import AddDatabase, AddService, EditError, Link, Remove, SetStack, Unlink, apply
from common_ground.extract import extract

FIXTURES = Path(__file__).parent / "fixtures"
HAS_TERRAFORM = shutil.which("terraform") is not None


def shape(repo):
    g = extract(repo)
    # the image is cloud-specific (each cloud has its own placeholder): checked on its own below
    nodes = {n.id: {k: v for k, v in n.props.items() if k != "image"} for n in g.nodes_at(1)}
    links = {(r.source, r.target): r.props["access"] for n in g.nodes_at(1) for r in g.relations_from(n.id)
             if r.kind == "link" and r.target.startswith("database:")}
    return nodes, links


@pytest.fixture(params=["gcp", "aws"])
def empty(request, tmp_path: Path) -> Path:
    (tmp_path / CONFIG_FILE).write_text(f'provider = "{request.param}"\n')
    return tmp_path


def fmt_clean(repo: Path) -> None:
    if HAS_TERRAFORM:
        r = subprocess.run(["terraform", "fmt", "-check", "-recursive", str(repo / "infra")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr


def test_full_scenario(empty):
    svc = {"framework": "fastapi", "exposure": "public", "min_instances": 0, "max_instances": 3, "ui": "none"}
    db = {"engine": "postgres", "size": "small"}

    apply(empty, AddService("orders", framework="fastapi", exposure="public"))
    assert shape(empty) == ({"service:orders": svc}, {})
    fmt_clean(empty)

    apply(empty, AddDatabase("main", engine="postgres", size="small"))
    apply(empty, Link("orders", "main", access="ro"))
    assert shape(empty)[1] == {("service:orders", "database:main"): "ro"}

    apply(empty, Link("orders", "main", access="rw"))
    assert shape(empty)[1] == {("service:orders", "database:main"): "rw"}

    apply(empty, SetStack("service:orders", {"exposure": "internal", "min_instances": 1, "max_instances": 4}))
    apply(empty, SetStack("database:main", {"size": "large"}))
    nodes, _ = shape(empty)
    assert nodes["service:orders"] == {**svc, "exposure": "internal", "min_instances": 1, "max_instances": 4}
    assert nodes["database:main"] == {**db, "size": "large"}
    fmt_clean(empty)

    apply(empty, Unlink("orders", "main"))
    assert shape(empty)[1] == {}

    apply(empty, Remove("database:main"))
    apply(empty, Remove("service:orders"))
    assert shape(empty) == ({}, {})
    assert sorted(p.name for p in (empty / "infra").iterdir()) == ["providers.tf"]


def test_aws_generated_service_resources(tmp_path):
    (tmp_path / CONFIG_FILE).write_text('provider = "aws"\nregion = "eu-west-1"\n')
    apply(tmp_path, AddService("orders", framework="fastapi"))
    text = (tmp_path / "infra" / "orders.tf").read_text()
    for needle in ('resource "aws_ecs_service" "orders"', 'resource "aws_ecs_task_definition" "orders"',
                   'resource "aws_appautoscaling_target" "orders"', "orders_env = {",
                   "environment = [for k, v in local.orders_env : { name = k, value = v }]"):
        assert needle in text
    providers = (tmp_path / "infra" / "providers.tf").read_text()
    assert 'region = "eu-west-1"' in providers and 'resource "aws_ecs_cluster" "main"' in providers


def test_aws_hand_written_service_without_env_local_is_refused(tmp_path):
    repo = tmp_path / "r"
    shutil.copytree(FIXTURES / "aws_basic", repo)
    with pytest.raises(EditError) as e:
        apply(repo, Link("billing", "analytics"))
    assert e.value.code == "UNSUPPORTED_LAYOUT"
    assert "billing_env" in str(e.value)


def test_aws_hand_written_link_unlinks_by_value(tmp_path):
    repo = tmp_path / "r"
    shutil.copytree(FIXTURES / "aws_basic", repo)
    apply(repo, Unlink("orders", "main"))  # removes DB_CONNECTION = aws_db_instance.main.endpoint
    assert ("service:orders", "database:main") not in shape(repo)[1]


# ---- static sites, calls, third parties -------------------------------------

from common_ground.edits import AddStaticSite, Call, DropThirdParty, Uncall, UseThirdParty  # noqa: E402


def relations(repo):
    g = extract(repo)
    return {(r.kind, r.source, r.target): dict(r.props) for n in g.nodes_at(1) for r in g.relations_from(n.id)}


def ids(repo):
    return [n.id for n in extract(repo).nodes_at(1)]


def test_apps_sites_and_third_parties_scenario(empty):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddService("billing", framework="django"))
    apply(empty, AddStaticSite("web", framework="react"))
    assert extract(empty).get("static_site:web").props == {"framework": "react"}
    assert (empty / "sites" / "web" / "package.json").exists()
    fmt_clean(empty)

    apply(empty, Call("static_site:web", "service:api"))
    apply(empty, Call("service:api", "service:billing"))
    assert relations(empty) == {
        ("call", "static_site:web", "service:api"): {"env": ["API_URL"]},
        ("call", "service:api", "service:billing"): {"env": ["BILLING_URL"]},
    }
    fmt_clean(empty)

    apply(empty, UseThirdParty("billing", "stripe"))
    apply(empty, UseThirdParty("api", "stripe"))  # shares the same vault secret
    use = {"env": ["STRIPE_API_KEY"], "secret": True}
    assert relations(empty)[("use", "service:billing", "third_party:stripe")] == use
    assert relations(empty)[("use", "service:api", "third_party:stripe")] == use
    assert len(extract(empty).get("third_party:stripe").source_refs) == 1
    fmt_clean(empty)

    with pytest.raises(EditError) as e:
        apply(empty, Remove("service:billing"))  # api calls it
    assert e.value.code == "IN_USE"

    apply(empty, Uncall("service:api", "service:billing"))
    apply(empty, Uncall("static_site:web", "service:api"))
    apply(empty, DropThirdParty("api", "stripe"))
    assert "third_party:stripe" in ids(empty)  # billing still uses it
    apply(empty, Remove("third_party:stripe"))  # drops it everywhere, and its secret
    assert [k for k in relations(empty)] == []
    fmt_clean(empty)

    for node in ("static_site:web", "service:api", "service:billing"):
        apply(empty, Remove(node))
    assert ids(empty) == []
    assert sorted(p.name for p in (empty / "infra").iterdir()) == ["providers.tf"]
    assert (empty / "sites" / "web").exists()  # code is never deleted


@pytest.mark.parametrize("edit, code", [
    (Call("service:api", "service:api"), "INVALID_VALUE"),
    (Call("service:api", "database:main"), "INVALID_VALUE"),
    (Call("database:main", "service:api"), "INVALID_VALUE"),
    (Call("service:api", "service:ghost"), "UNKNOWN_NODE"),
    (Uncall("service:api", "service:billing"), "NOT_LINKED"),
    (UseThirdParty("api", "Stripe!"), "INVALID_NAME"),
    (DropThirdParty("api", "stripe"), "NOT_LINKED"),
    (AddStaticSite("web", framework="angular"), "INVALID_VALUE"),
    (SetStack("static_site:site", {"framework": "vue"}), "IMMUTABLE"),
])
def test_refusals(empty, edit, code):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddService("billing", framework="fastapi"))
    apply(empty, AddDatabase("main", engine="postgres", size="small"))
    apply(empty, AddStaticSite("site", framework="vanilla"))
    with pytest.raises(EditError) as e:
        apply(empty, edit)
    assert e.value.code == code


def test_repeated_call_or_use_is_refused(empty):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddService("billing", framework="fastapi"))
    apply(empty, Call("service:api", "service:billing"))
    apply(empty, UseThirdParty("api", "stripe"))
    for edit in (Call("service:api", "service:billing"), UseThirdParty("api", "stripe")):
        with pytest.raises(EditError) as e:
            apply(empty, edit)
        assert e.value.code == "ALREADY_EXISTS"


@pytest.mark.parametrize("fixture", ["gcp_basic", "aws_basic"])
def test_hand_written_fixture_edits(fixture, tmp_path):
    repo = tmp_path / "r"
    shutil.copytree(FIXTURES / fixture, repo)
    apply(repo, Uncall("service:orders", "service:billing"))  # env var written by hand
    assert ("call", "service:orders", "service:billing") not in relations(repo)
    if fixture == "gcp_basic":
        apply(repo, UseThirdParty("orders", "stripe"))  # reuses the existing secret
        assert len(extract(repo).get("third_party:stripe").source_refs) == 1
    else:
        # hand-written ECS task: no local.orders_secrets map to add the secret to
        with pytest.raises(EditError) as e:
            apply(repo, UseThirdParty("orders", "stripe"))
        assert e.value.code == "UNSUPPORTED_LAYOUT" and "orders_secrets" in str(e.value)
    # the site's config.json is inline jsonencode({...}): read, but not editable
    with pytest.raises(EditError) as e:
        apply(repo, Uncall("static_site:web", "service:orders"))
    assert e.value.code == "UNSUPPORTED_LAYOUT"


@pytest.mark.parametrize("framework, entry", [
    ("vanilla", "src/main.ts"), ("react", "src/main.tsx"), ("vue", "src/App.vue"),
])
def test_static_site_skeletons_read_back_in_typescript(empty, framework, entry):
    apply(empty, AddStaticSite("site", framework=framework))
    assert extract(empty).get("static_site:site").props == {"framework": framework}
    folder = empty / "sites" / "site"
    assert (folder / entry).exists()
    assert (folder / "tsconfig.json").exists()  # TypeScript by default
    assert '"typescript"' in (folder / "package.json").read_text()
    assert "/config.json" in "".join(p.read_text() for p in (folder / "src").rglob("*.*"))


# ---- service image -----------------------------------------------------------

PLACEHOLDER = {"gcp": "us-docker.pkg.dev/cloudrun/container/hello",
               "aws": "public.ecr.aws/docker/library/nginx:latest"}


def provider_of(repo):
    return "aws" if 'provider = "aws"' in (repo / CONFIG_FILE).read_text() else "gcp"


def image(repo, service="orders"):
    return extract(repo).get(f"service:{service}").props["image"]


def test_new_service_runs_the_placeholder_until_given_an_image(empty):
    apply(empty, AddService("orders", framework="fastapi"))
    assert image(empty) == PLACEHOLDER[provider_of(empty)]


def test_add_service_with_its_ci_image(empty):
    apply(empty, AddService("orders", framework="fastapi", image="europe-docker.pkg.dev/acme/orders:1.4.2"))
    assert image(empty) == "europe-docker.pkg.dev/acme/orders:1.4.2"
    fmt_clean(empty)


def test_set_image_on_a_generated_service(empty):
    apply(empty, AddService("orders", framework="fastapi"))
    apply(empty, SetStack("service:orders", {"image": "123456789.dkr.ecr.eu-west-1.amazonaws.com/orders@sha256:abc"}))
    assert image(empty) == "123456789.dkr.ecr.eu-west-1.amazonaws.com/orders@sha256:abc"
    fmt_clean(empty)


@pytest.mark.parametrize("fixture", ["gcp_basic", "aws_basic"])
def test_set_image_on_a_hand_written_service(fixture, tmp_path):
    repo = tmp_path / "r"
    shutil.copytree(FIXTURES / fixture, repo)
    before = (repo / "infra" / "services.tf").read_text()
    apply(repo, SetStack("service:billing", {"image": "acme/billing:2.0.0"}))
    assert image(repo, "billing") == "acme/billing:2.0.0"
    assert image(repo, "orders") != "acme/billing:2.0.0"  # only billing's image changed
    after = (repo / "infra" / "services.tf").read_text()
    assert len(after.splitlines()) == len(before.splitlines())  # a value swap, nothing else


@pytest.mark.parametrize("bad", ["", "has space:1", 'quote"d', "${var.image}", "UPPER/Case:1"])
def test_invalid_image_is_refused(empty, bad):
    with pytest.raises(EditError) as e:
        apply(empty, AddService("orders", framework="fastapi", image=bad))
    assert e.value.code == "INVALID_VALUE"


# ---- cache ---------------------------------------------------------------------------

from common_ground.edits import AddCache, LinkCache, UnlinkCache  # noqa: E402


def test_cache_scenario(empty):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddCache("cache", size="small"))
    assert extract(empty).get("cache:cache").props == {"engine": "redis", "size": "small"}
    fmt_clean(empty)

    apply(empty, LinkCache("api", "cache"))
    assert relations(empty) == {("link", "service:api", "cache:cache"): {"env": ["CACHE_URL"]}}
    fmt_clean(empty)

    apply(empty, SetStack("cache:cache", {"size": "large"}))
    assert extract(empty).get("cache:cache").props["size"] == "large"

    with pytest.raises(EditError) as e:
        apply(empty, Remove("cache:cache"))
    assert e.value.code == "IN_USE"

    apply(empty, UnlinkCache("api", "cache"))
    apply(empty, Remove("cache:cache"))
    apply(empty, Remove("service:api"))
    assert ids(empty) == []
    assert sorted(p.name for p in (empty / "infra").iterdir()) == ["providers.tf"]


def test_two_caches_share_one_vpc_route_on_gcp(tmp_path):
    (tmp_path / CONFIG_FILE).write_text('provider = "gcp"\n')
    apply(tmp_path, AddService("api", framework="fastapi"))
    for name in ("a", "b"):
        apply(tmp_path, AddCache(name, size="small"))
        apply(tmp_path, LinkCache("api", name))
    text = (tmp_path / "infra" / "api.tf").read_text()
    assert text.count("vpc_access {") == 1  # Cloud Run reaches Memorystore's private IP through the VPC


@pytest.mark.parametrize("edit, code", [
    (AddCache("c", size="huge"), "INVALID_VALUE"),
    (LinkCache("api", "ghost"), "UNKNOWN_NODE"),
    (UnlinkCache("api", "c"), "NOT_LINKED"),
])
def test_cache_refusals(empty, edit, code):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddCache("c", size="small"))
    with pytest.raises(EditError) as e:
        apply(empty, edit)
    assert e.value.code == code


def test_linking_a_cache_twice_is_refused(empty):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddCache("c", size="small"))
    apply(empty, LinkCache("api", "c"))
    with pytest.raises(EditError) as e:
        apply(empty, LinkCache("api", "c"))
    assert e.value.code == "ALREADY_EXISTS"


@pytest.mark.parametrize("fixture", ["gcp_basic", "aws_basic"])
def test_hand_written_cache_link_can_be_removed(fixture, tmp_path):
    repo = tmp_path / "r"
    shutil.copytree(FIXTURES / fixture, repo)
    apply(repo, UnlinkCache("orders", "sessions"))
    assert ("link", "service:orders", "cache:sessions") not in relations(repo)


# ---- MongoDB (Atlas) -----------------------------------------------------------------

def test_mongodb_scenario(empty):
    provider = "aws" if "aws" in (empty / CONFIG_FILE).read_text() else "gcp"
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddDatabase("events", engine="mongodb", size="small"))
    node = extract(empty).get("database:events")
    assert node.props == {"engine": "mongodb", "size": "small"}
    assert node.source_refs[0].address == "mongodbatlas_advanced_cluster.events"
    tf = (empty / "infra" / "events_db.tf").read_text()
    assert f'provider_name = "{provider.upper()}"' in tf  # Atlas runs it in your cloud
    atlas = (empty / "infra" / "atlas.tf").read_text()  # Atlas's own provider, next to the cloud's
    assert 'provider "mongodbatlas"' in atlas and 'variable "atlas_project_id"' in atlas
    fmt_clean(empty)

    # Terraform accepts one required_providers block per module: Atlas joins the cloud's
    infra = "\n".join(p.read_text() for p in (empty / "infra").glob("*.tf"))
    assert infra.count("required_providers") == 1 and 'source  = "mongodb/mongodbatlas"' in infra

    apply(empty, AddDatabase("logs", engine="mongodb", size="medium"))
    assert (empty / "infra" / "atlas.tf").read_text().count('provider "mongodbatlas"') == 1

    apply(empty, Link("api", "events", access="ro"))
    assert shape(empty)[1] == {("service:api", "database:events"): "ro"}
    text = (empty / "infra" / "api.tf").read_text()
    assert "EVENTS_DB_CONNECTION" in text and "mongodbatlas_advanced_cluster.events.connection_strings" in text
    apply(empty, Link("api", "events", access="rw"))
    assert shape(empty)[1] == {("service:api", "database:events"): "rw"}

    apply(empty, SetStack("database:events", {"size": "large"}))
    assert extract(empty).get("database:events").props["size"] == "large"
    fmt_clean(empty)

    apply(empty, Unlink("api", "events"))
    assert shape(empty)[1] == {}
    for name in ("database:events", "database:logs", "service:api"):
        apply(empty, Remove(name))
    assert sorted(p.name for p in (empty / "infra").iterdir()) == ["providers.tf"]
    assert "mongodbatlas" not in (empty / "infra" / "providers.tf").read_text()


def test_sql_and_mongodb_side_by_side(empty):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddDatabase("main", engine="postgres", size="small"))
    apply(empty, AddDatabase("events", engine="mongodb", size="small"))
    apply(empty, Link("api", "main"))
    apply(empty, Link("api", "events"))
    assert shape(empty)[1] == {("service:api", "database:main"): "rw", ("service:api", "database:events"): "rw"}
    apply(empty, Unlink("api", "main"))
    assert shape(empty)[1] == {("service:api", "database:events"): "rw"}


def test_nosql_is_no_longer_an_engine(empty):
    with pytest.raises(EditError) as e:
        apply(empty, AddDatabase("events", engine="nosql"))
    assert e.value.code == "INVALID_VALUE"


# ---- bucket --------------------------------------------------------------------------

from common_ground.edits import AddBucket, LinkBucket, UnlinkBucket  # noqa: E402


def test_bucket_scenario(empty):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddBucket("uploads"))
    assert extract(empty).get("bucket:uploads").props == {}
    fmt_clean(empty)

    apply(empty, LinkBucket("api", "uploads", access="ro"))
    assert relations(empty)[("link", "service:api", "bucket:uploads")] == {"access": "ro", "env": ["UPLOADS_BUCKET"]}
    fmt_clean(empty)
    apply(empty, LinkBucket("api", "uploads", access="rw"))
    assert relations(empty)[("link", "service:api", "bucket:uploads")] == {"access": "rw", "env": ["UPLOADS_BUCKET"]}
    fmt_clean(empty)

    with pytest.raises(EditError) as e:
        apply(empty, Remove("bucket:uploads"))
    assert e.value.code == "IN_USE"

    apply(empty, UnlinkBucket("api", "uploads"))
    assert relations(empty) == {}
    apply(empty, Remove("bucket:uploads"))
    apply(empty, Remove("service:api"))
    assert ids(empty) == []
    assert sorted(p.name for p in (empty / "infra").iterdir()) == ["providers.tf"]


def test_removing_a_service_takes_its_bucket_grants_with_it(empty):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddBucket("uploads"))
    apply(empty, LinkBucket("api", "uploads", access="rw"))
    apply(empty, Remove("service:api"))
    assert ids(empty) == ["bucket:uploads"]
    text = "\n".join(p.read_text() for p in (empty / "infra").glob("*.tf"))
    assert "api" not in text.replace("aws", "")  # no grant left pointing at a removed app
    fmt_clean(empty)


def test_a_bucket_is_not_a_static_site(empty):
    apply(empty, AddStaticSite("web", framework="react"))
    apply(empty, AddBucket("uploads"))
    assert sorted(ids(empty)) == ["bucket:uploads", "static_site:web"]


@pytest.mark.parametrize("edit, code", [
    (AddBucket("Bad Name"), "INVALID_NAME"),
    (LinkBucket("api", "b", access="admin"), "INVALID_VALUE"),
    (LinkBucket("api", "ghost"), "UNKNOWN_NODE"),
    (UnlinkBucket("api", "b"), "NOT_LINKED"),
])
def test_bucket_refusals(empty, edit, code):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddBucket("b"))
    with pytest.raises(EditError) as e:
        apply(empty, edit)
    assert e.value.code == code


@pytest.mark.parametrize("fixture", ["gcp_basic", "aws_basic"])
def test_hand_written_bucket_link_can_change_and_go(fixture, tmp_path):
    repo = tmp_path / "r"
    shutil.copytree(FIXTURES / fixture, repo)
    apply(repo, LinkBucket("orders", "assets", access="rw"))
    assert relations(repo)[("link", "service:orders", "bucket:assets")]["access"] == "rw"
    apply(repo, UnlinkBucket("orders", "assets"))
    assert ("link", "service:orders", "bucket:assets") not in relations(repo)


def test_aws_services_get_a_task_role(tmp_path):
    (tmp_path / CONFIG_FILE).write_text('provider = "aws"\n')
    apply(tmp_path, AddService("api", framework="fastapi"))
    text = (tmp_path / "infra" / "api.tf").read_text()
    assert 'resource "aws_iam_role" "api_task"' in text
    assert "task_role_arn            = aws_iam_role.api_task.arn" in text


# ---- queue ---------------------------------------------------------------------------

from common_ground.edits import AddQueue, LinkQueue, UnlinkQueue  # noqa: E402

QUEUE_ENV = {"gcp": {"send": "JOBS_TOPIC", "receive": "JOBS_SUBSCRIPTION"},
             "aws": {"send": "JOBS_QUEUE_URL", "receive": "JOBS_QUEUE_URL"}}


def provider_of(repo):
    return "aws" if "aws" in (repo / CONFIG_FILE).read_text() else "gcp"


def test_queue_scenario(empty):
    env = QUEUE_ENV[provider_of(empty)]
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddService("mailer", framework="fastapi"))
    apply(empty, AddQueue("jobs"))
    assert extract(empty).get("queue:jobs").props == {}
    fmt_clean(empty)

    apply(empty, LinkQueue("api", "jobs", mode="send"))
    apply(empty, LinkQueue("mailer", "jobs", mode="receive"))
    rels = relations(empty)
    assert rels[("link", "service:api", "queue:jobs")] == {"mode": "send", "env": [env["send"]]}
    assert rels[("link", "service:mailer", "queue:jobs")] == {"mode": "receive", "env": [env["receive"]]}
    fmt_clean(empty)

    apply(empty, LinkQueue("api", "jobs", mode="receive"))  # linking again changes the mode
    assert relations(empty)[("link", "service:api", "queue:jobs")]["mode"] == "receive"

    with pytest.raises(EditError) as e:
        apply(empty, Remove("queue:jobs"))
    assert e.value.code == "IN_USE"

    apply(empty, UnlinkQueue("api", "jobs"))
    apply(empty, Remove("service:mailer"))  # its grant goes with it
    assert relations(empty) == {}
    apply(empty, Remove("queue:jobs"))
    apply(empty, Remove("service:api"))
    assert sorted(p.name for p in (empty / "infra").iterdir()) == ["providers.tf"]


@pytest.mark.parametrize("edit, code", [
    (AddQueue("Bad Name"), "INVALID_NAME"),
    (LinkQueue("api", "q", mode="both"), "INVALID_VALUE"),
    (LinkQueue("api", "ghost"), "UNKNOWN_NODE"),
    (UnlinkQueue("api", "q"), "NOT_LINKED"),
])
def test_queue_refusals(empty, edit, code):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddQueue("q"))
    with pytest.raises(EditError) as e:
        apply(empty, edit)
    assert e.value.code == code


def test_gcp_queue_is_a_topic_with_one_subscription(tmp_path):
    (tmp_path / CONFIG_FILE).write_text('provider = "gcp"\n')
    apply(tmp_path, AddQueue("jobs"))
    text = (tmp_path / "infra" / "jobs_queue.tf").read_text()
    assert 'resource "google_pubsub_topic" "jobs"' in text
    assert 'resource "google_pubsub_subscription" "jobs"' in text


# ---- worker --------------------------------------------------------------------------

from common_ground.edits import AddWorker  # noqa: E402

WORKER_TYPE = {"gcp": "google_cloud_run_v2_worker_pool", "aws": "aws_ecs_service"}


def test_worker_scenario(empty):
    provider = provider_of(empty)
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddWorker("mailer", instances=2))
    node = extract(empty).get("worker:mailer")
    assert {k: v for k, v in node.props.items() if k != "image"} == {"instances": 2}
    assert node.source_refs[0].address == f"{WORKER_TYPE[provider]}.mailer"
    assert (empty / "services" / "mailer" / "worker.py").exists()
    assert extract(empty).get("service:api").kind == "service"  # a worker is not read as a service
    fmt_clean(empty)

    # a worker uses what a service uses, and calls services
    apply(empty, AddDatabase("main", engine="postgres", size="small"))
    apply(empty, AddQueue("jobs"))
    apply(empty, AddBucket("files"))
    apply(empty, AddCache("hot"))
    for edit in [Link("mailer", "main", access="ro"), LinkQueue("mailer", "jobs", mode="receive"),
                 LinkBucket("mailer", "files", access="rw"), LinkCache("mailer", "hot"),
                 UseThirdParty("mailer", "sendgrid"), Call("worker:mailer", "service:api")]:
        apply(empty, edit)
    rels = relations(empty)
    assert {target for (_, source, target) in rels if source == "worker:mailer"} == {
        "database:main", "queue:jobs", "bucket:files", "cache:hot", "third_party:sendgrid", "service:api"}
    assert rels[("link", "worker:mailer", "queue:jobs")]["mode"] == "receive"
    fmt_clean(empty)

    apply(empty, SetStack("worker:mailer", {"instances": 3}))
    assert extract(empty).get("worker:mailer").props["instances"] == 3
    fmt_clean(empty)

    apply(empty, Remove("worker:mailer"))  # its env vars and grants go with it
    assert "worker:mailer" not in ids(empty)
    assert not any(source == "worker:mailer" for (_, source, _) in relations(empty))
    fmt_clean(empty)


@pytest.mark.parametrize("edit, code", [
    (Call("service:api", "worker:mailer"), "INVALID_VALUE"),  # a worker has no URL
    (AddService("mailer", framework="fastapi"), "ALREADY_EXISTS"),  # one name per app
    (AddWorker("mailer2", instances=0), "INVALID_VALUE"),
    (SetStack("worker:mailer", {"exposure": "public"}), "INVALID_VALUE"),
])
def test_worker_refusals(empty, edit, code):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddWorker("mailer"))
    with pytest.raises(EditError) as e:
        apply(empty, edit)
    assert e.value.code == code


# ---- job ----------------------------------------------------------------------------

from common_ground.edits import AddJob  # noqa: E402

JOB_TYPE = {"gcp": "google_cloud_run_v2_job", "aws": "aws_ecs_task_definition"}
SCHEDULER = {"gcp": "google_cloud_scheduler_job", "aws": "aws_scheduler_schedule"}


def infra_text(repo):
    return "".join(p.read_text() for p in sorted((repo / "infra").glob("*.tf")))


def test_job_scenario(empty):
    provider = provider_of(empty)
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddJob("report"))  # on demand
    node = extract(empty).get("job:report")
    assert {k: v for k, v in node.props.items() if k != "image"} == {"schedule": ""}
    assert node.source_refs[0].address == f"{JOB_TYPE[provider]}.report"
    assert (empty / "services" / "report" / "job.py").exists()
    assert extract(empty).get("service:api").kind == "service"  # a job is not read as a service
    assert SCHEDULER[provider] not in infra_text(empty)
    fmt_clean(empty)

    # a job uses what a service uses, and calls services
    apply(empty, AddDatabase("main", engine="postgres", size="small"))
    apply(empty, AddQueue("jobs"))
    apply(empty, AddBucket("files"))
    apply(empty, AddCache("hot"))
    for edit in [Link("report", "main", access="ro"), LinkQueue("report", "jobs", mode="send"),
                 LinkBucket("report", "files", access="rw"), LinkCache("report", "hot"),
                 UseThirdParty("report", "sendgrid"), Call("job:report", "service:api")]:
        apply(empty, edit)
    rels = relations(empty)
    assert {target for (_, source, target) in rels if source == "job:report"} == {
        "database:main", "queue:jobs", "bucket:files", "cache:hot", "third_party:sendgrid", "service:api"}
    fmt_clean(empty)

    # on a schedule (cron, UTC), then a different one, then on demand again
    for schedule in ["0 3 * * *", "30 2 * * 1", "*/15 * * * *"]:
        apply(empty, SetStack("job:report", {"schedule": schedule}))
        assert extract(empty).get("job:report").props["schedule"] == schedule
        assert SCHEDULER[provider] in infra_text(empty)
        fmt_clean(empty)
    apply(empty, SetStack("job:report", {"schedule": ""}))
    assert extract(empty).get("job:report").props["schedule"] == ""
    assert SCHEDULER[provider] not in infra_text(empty)

    apply(empty, AddJob("nightly", schedule="0 4 * * *"))
    assert extract(empty).get("job:nightly").props["schedule"] == "0 4 * * *"
    fmt_clean(empty)

    apply(empty, Remove("job:report"))  # its env vars and grants go with it
    apply(empty, Remove("job:nightly"))  # and its schedule
    assert not any(i.startswith("job:") for i in ids(empty))
    assert not any(source.startswith("job:") for (_, source, _) in relations(empty))
    assert SCHEDULER[provider] not in infra_text(empty)
    fmt_clean(empty)


@pytest.mark.parametrize("edit, code", [
    (Call("service:api", "job:report"), "INVALID_VALUE"),  # a job has no URL
    (AddService("report", framework="fastapi"), "ALREADY_EXISTS"),  # one name per app
    (AddWorker("report"), "ALREADY_EXISTS"),
    (AddJob("x", schedule="every day"), "INVALID_VALUE"),
    (AddJob("x", schedule="0 3 1 * 1"), "INVALID_VALUE"),  # day of month and weekday: not portable
    (SetStack("job:report", {"schedule": "61 * * * *"}), "INVALID_VALUE"),
    (SetStack("job:report", {"exposure": "public"}), "INVALID_VALUE"),
])
def test_job_refusals(empty, edit, code):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddJob("report"))
    with pytest.raises(EditError) as e:
        apply(empty, edit)
    assert e.value.code == code


# ---- topic (fan-out) -----------------------------------------------------------------

from common_ground.edits import AddTopic, LinkTopic, UnlinkTopic  # noqa: E402

TOPIC_ENV = {"gcp": {"publish": "ORDERS_TOPIC", "subscribe": "ORDERS_SUBSCRIPTION"},
             "aws": {"publish": "ORDERS_TOPIC_ARN", "subscribe": "ORDERS_QUEUE_URL"}}
# each subscriber gets its own copy of every message: one subscription per subscriber
SUBSCRIPTION = {"gcp": 'resource "google_pubsub_subscription"', "aws": 'resource "aws_sns_topic_subscription"'}


def subscriptions(repo):
    return infra_text(repo).count(SUBSCRIPTION[provider_of(repo)])


def test_topic_scenario(empty):
    provider = provider_of(empty)
    env = TOPIC_ENV[provider]
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddService("audit", framework="fastapi"))
    apply(empty, AddWorker("mailer", instances=1))
    apply(empty, AddTopic("orders"))
    node = extract(empty).get("topic:orders")
    assert node.props == {}
    assert node.source_refs[0].address == {"gcp": "google_pubsub_topic.orders", "aws": "aws_sns_topic.orders"}[provider]
    assert subscriptions(empty) == 0
    fmt_clean(empty)

    apply(empty, LinkTopic("api", "orders", mode="publish"))
    apply(empty, LinkTopic("mailer", "orders", mode="subscribe"))
    apply(empty, LinkTopic("audit", "orders", mode="subscribe"))
    rels = relations(empty)
    assert rels[("link", "service:api", "topic:orders")] == {"mode": "publish", "env": [env["publish"]]}
    assert rels[("link", "worker:mailer", "topic:orders")] == {"mode": "subscribe", "env": [env["subscribe"]]}
    assert rels[("link", "service:audit", "topic:orders")] == {"mode": "subscribe", "env": [env["subscribe"]]}
    assert subscriptions(empty) == 2
    assert not [i for i in ids(empty) if i.startswith("queue:")]  # a subscriber's own queue is not a Queue
    fmt_clean(empty)

    apply(empty, LinkTopic("api", "orders", mode="subscribe"))  # it now reads its own messages too
    assert topic_links(empty, "service:api") == [("publish", (env["publish"],)), ("subscribe", (env["subscribe"],))]
    assert subscriptions(empty) == 3

    with pytest.raises(EditError) as e:
        apply(empty, Remove("topic:orders"))
    assert e.value.code == "IN_USE"

    apply(empty, UnlinkTopic("mailer", "orders"))  # its subscription goes with the link
    assert subscriptions(empty) == 2
    apply(empty, Remove("service:audit"))  # and with the app
    assert subscriptions(empty) == 1
    apply(empty, UnlinkTopic("api", "orders"))
    assert relations(empty) == {}
    apply(empty, Remove("topic:orders"))
    for app in ("service:api", "worker:mailer"):
        apply(empty, Remove(app))
    assert sorted(p.name for p in (empty / "infra").iterdir()) == ["providers.tf"]


def topic_links(repo, app):
    g = extract(repo)
    return sorted((r.props["mode"], tuple(r.props["env"])) for r in g.relations_from(app) if r.target.startswith("topic:"))


def test_an_app_can_publish_and_subscribe_to_one_topic(empty):
    """Drop on a topic's left: publish; on its right: subscribe. One app may do both."""
    env = TOPIC_ENV[provider_of(empty)]
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddTopic("orders"))
    apply(empty, LinkTopic("api", "orders", mode="publish"))
    apply(empty, LinkTopic("api", "orders", mode="subscribe"))  # adds, keeps publishing
    assert topic_links(empty, "service:api") == [("publish", (env["publish"],)), ("subscribe", (env["subscribe"],))]
    assert subscriptions(empty) == 1
    fmt_clean(empty)

    with pytest.raises(EditError) as e:
        apply(empty, LinkTopic("api", "orders", mode="subscribe"))
    assert e.value.code == "ALREADY_LINKED"

    apply(empty, UnlinkTopic("api", "orders", mode="publish"))  # one mode goes, the other stays
    assert topic_links(empty, "service:api") == [("subscribe", (env["subscribe"],))]
    assert subscriptions(empty) == 1
    with pytest.raises(EditError) as e:
        apply(empty, UnlinkTopic("api", "orders", mode="publish"))
    assert e.value.code == "NOT_LINKED"
    apply(empty, LinkTopic("api", "orders", mode="publish"))
    apply(empty, UnlinkTopic("api", "orders", mode="subscribe"))
    assert topic_links(empty, "service:api") == [("publish", (env["publish"],))]
    assert subscriptions(empty) == 0

    apply(empty, LinkTopic("api", "orders", mode="subscribe"))
    apply(empty, UnlinkTopic("api", "orders"))  # no mode: both go
    assert topic_links(empty, "service:api") == []
    apply(empty, Remove("topic:orders"))
    apply(empty, Remove("service:api"))
    assert sorted(p.name for p in (empty / "infra").iterdir()) == ["providers.tf"]


@pytest.mark.parametrize("edit, code", [
    (AddTopic("Bad Name"), "INVALID_NAME"),
    (AddTopic("q"), "ALREADY_EXISTS"),  # topics and queues share a name space
    (AddQueue("t"), "ALREADY_EXISTS"),
    (LinkTopic("api", "t", mode="send"), "INVALID_VALUE"),
    (LinkTopic("api", "ghost"), "UNKNOWN_NODE"),
    (UnlinkTopic("api", "t"), "NOT_LINKED"),
    (UnlinkTopic("api", "t", mode="send"), "INVALID_VALUE"),
])
def test_topic_refusals(empty, edit, code):
    apply(empty, AddService("api", framework="fastapi"))
    apply(empty, AddQueue("q"))
    apply(empty, AddTopic("t"))
    with pytest.raises(EditError) as e:
        apply(empty, edit)
    assert e.value.code == code


def test_a_queue_is_still_a_queue_next_to_a_topic(empty):
    apply(empty, AddQueue("jobs"))
    apply(empty, AddTopic("orders"))
    assert {i for i in ids(empty) if i.startswith(("queue:", "topic:"))} == {"queue:jobs", "topic:orders"}
