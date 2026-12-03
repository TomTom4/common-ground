import shutil
from pathlib import Path

import pytest

from common_ground.concepts import ConceptGraph, Kind, Node, Relation, RelationKind, SourceRef
from common_ground.config import CONFIG_FILE
from common_ground.extract import ExtractError, extract

FIXTURES = Path(__file__).parent / "fixtures"


def svc(name, address_file, **props):
    return Node.create(
        Kind.SERVICE, name, props,
        [SourceRef(f"infra/{address_file}", f"google_cloud_run_v2_service.{name}")],
    )


def db(name, **props):
    return Node.create(
        Kind.DATABASE, name, props,
        [SourceRef("infra/database.tf", f"google_sql_database_instance.{name}")],
    )


def test_gcp_basic_golden():
    expected = ConceptGraph()
    expected.add(svc("orders", "services.tf", framework="fastapi", exposure="public",
                     min_instances=1, max_instances=10, ui="none",
                     image="europe-docker.pkg.dev/acme/orders:latest"))
    # Django with a templates/ folder renders HTML itself
    expected.add(svc("billing", "services.tf", framework="django", exposure="internal",
                     min_instances=0, max_instances=100, ui="ssr",
                     image="europe-docker.pkg.dev/acme/billing:latest"))
    expected.add(db("main", engine="postgres", size="medium"))
    expected.add(db("analytics", engine="mysql", size="small"))
    expected.add(Node.create(Kind.DATABASE, "events", {"engine": "mongodb", "size": "medium"},
                             [SourceRef("infra/database.tf", "mongodbatlas_advanced_cluster.events")]))
    expected.add(Node.create(Kind.STATIC_SITE, "web", {"framework": "react"},
                             [SourceRef("infra/web.tf", "google_storage_bucket.web")]))
    expected.add(Node.create(Kind.THIRD_PARTY, "stripe", {},
                             [SourceRef("infra/secrets.tf", "google_secret_manager_secret.stripe_api_key")]))
    expected.add(Node.create(Kind.THIRD_PARTY, "sendgrid", {}, []))
    expected.add(Node.create(Kind.CACHE, "sessions", {"engine": "redis", "size": "small"},
                             [SourceRef("infra/cache.tf", "google_redis_instance.sessions")]))
    expected.add(Node.create(Kind.QUEUE, "jobs", {},
                             [SourceRef("infra/queue.tf", "google_pubsub_topic.jobs")]))
    expected.add(Node.create(Kind.BUCKET, "assets", {},
                             [SourceRef("infra/services.tf", "google_storage_bucket.assets")]))
    # env var reference and Cloud SQL volume both count as a link
    expected.link(Relation(RelationKind.LINK, "service:orders", "database:main", {"access": "rw"}))
    expected.link(Relation(RelationKind.LINK, "service:billing", "database:main", {"access": "rw"}))
    # a MongoDB Atlas cluster is a database; any reference to it links
    expected.link(Relation(RelationKind.LINK, "service:billing", "database:events", {"access": "rw"}))
    # an env var referencing a cache links the app to it
    expected.link(Relation(RelationKind.LINK, "service:orders", "cache:sessions", {"env": ["SESSIONS_URL"]}))
    # a queue: the app holding the topic sends, the one holding the subscription receives
    expected.link(Relation(RelationKind.LINK, "service:orders", "queue:jobs", {"mode": "send", "env": ["JOBS_TOPIC"]}))
    expected.link(Relation(RelationKind.LINK, "service:billing", "queue:jobs",
                           {"mode": "receive", "env": ["JOBS_SUBSCRIPTION"]}))
    # an env var naming a bucket links the app to it; its IAM grant says read-only or read-write
    expected.link(Relation(RelationKind.LINK, "service:orders", "bucket:assets",
                           {"access": "ro", "env": ["ASSETS_BUCKET"]}))
    # an env var holding another app's URL is a call; so is a key in a site's config.json
    expected.link(Relation(RelationKind.CALL, "service:orders", "service:billing", {"env": ["BILLING_URL"]}))
    expected.link(Relation(RelationKind.CALL, "static_site:web", "service:orders", {"env": ["ORDERS_URL"]}))
    # third parties: a secret from the vault, or a plain https URL
    expected.link(Relation(RelationKind.USE, "service:billing", "third_party:stripe",
                           {"env": ["STRIPE_API_KEY"], "secret": True}))
    expected.link(Relation(RelationKind.USE, "service:billing", "third_party:sendgrid",
                           {"env": ["SENDGRID_URL"], "secret": False}))

    assert extract(FIXTURES / "gcp_basic") == expected


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / CONFIG_FILE).write_text('provider = "gcp"\n')
    return tmp_path


def test_empty_repo_gives_empty_graph(repo):
    assert extract(repo) == ConceptGraph()


def test_service_without_folder_has_unknown_framework(repo):
    (repo / "infra").mkdir()
    (repo / "infra" / "main.tf").write_text(
        'resource "google_cloud_run_v2_service" "api" {\n  name = "api"\n}\n'
    )
    node = extract(repo).get("service:api")
    assert node.props["framework"] == "unknown"
    assert node.props["exposure"] == "public"  # Cloud Run default ingress is ALL


def test_custom_infra_and_services_paths(tmp_path):
    shutil.copytree(FIXTURES / "gcp_basic", tmp_path / "r")
    r = tmp_path / "r"
    (r / "infra").rename(r / "tf")
    (r / "services").rename(r / "apps")
    (r / CONFIG_FILE).write_text('provider = "gcp"\n\n[paths]\ninfra = "tf"\nservices = "apps"\n')

    graph = extract(r)
    orders = graph.get("service:orders")
    assert orders.props["framework"] == "fastapi"
    assert orders.source_refs[0].path == "tf/services.tf"


def test_invalid_hcl_is_a_typed_error_naming_the_file(repo):
    (repo / "infra").mkdir()
    (repo / "infra" / "broken.tf").write_text('resource "x" "y" {\n')
    with pytest.raises(ExtractError) as e:
        extract(repo)
    assert e.value.code == "TERRAFORM_PARSE_ERROR"
    assert "infra/broken.tf" in str(e.value)




def _frozen(props, skip=("image",)):
    # the image names a cloud-specific registry: not part of what must match across clouds
    return tuple(sorted((k, tuple(v) if isinstance(v, list) else v) for k, v in props.items() if k not in skip))


def _shape(graph: ConceptGraph):
    """Concepts without code locations: what must be equal across clouds."""
    nodes = {(n.id, _frozen(n.props)) for n in graph.nodes_at(1)}
    # queues are native per cloud: their env vars differ (JOBS_TOPIC on GCP, JOBS_QUEUE_URL on AWS)
    links = {(r.kind, r.source, r.target,
              _frozen(r.props, ("image", "env") if r.target.startswith("queue:") else ("image",)))
             for n in graph.nodes_at(1) for r in graph.relations_from(n.id)}
    return nodes, links


def test_aws_and_gcp_fixtures_give_the_same_concepts():
    assert _shape(extract(FIXTURES / "aws_basic")) == _shape(extract(FIXTURES / "gcp_basic"))


def test_aws_image_comes_from_the_task_definition():
    g = extract(FIXTURES / "aws_basic")
    assert g.get("service:orders").props["image"] == "acme/orders:latest"
    assert g.get("service:billing").props["image"] == "acme/billing:latest"


def test_aws_source_refs_point_at_ecs_rds_s3_and_secrets_manager():
    g = extract(FIXTURES / "aws_basic")
    assert g.get("service:orders").source_refs[0] == SourceRef("infra/services.tf", "aws_ecs_service.orders")
    assert g.get("database:main").source_refs[0] == SourceRef("infra/database.tf", "aws_db_instance.main")
    assert g.get("database:events").source_refs[0] == SourceRef("infra/database.tf", "mongodbatlas_advanced_cluster.events")
    assert g.get("static_site:web").source_refs[0] == SourceRef("infra/web.tf", "aws_s3_bucket.web")
    assert g.get("third_party:stripe").source_refs[0] == SourceRef(
        "infra/secrets.tf", "aws_secretsmanager_secret.stripe_api_key")
    assert g.get("cache:sessions").source_refs[0] == SourceRef("infra/cache.tf", "aws_elasticache_cluster.sessions")
    assert g.get("queue:jobs").source_refs[0] == SourceRef("infra/queue.tf", "aws_sqs_queue.jobs")
    assert g.get("bucket:assets").source_refs[0] == SourceRef("infra/services.tf", "aws_s3_bucket.assets")


@pytest.mark.parametrize("gb, size", [(1, "small"), (5, "medium"), (20, "large")])
def test_gcp_cache_size_comes_from_memory(repo, gb, size):
    (repo / "infra").mkdir()
    (repo / "infra" / "c.tf").write_text(
        f'resource "google_redis_instance" "c" {{\n  memory_size_gb = {gb}\n  redis_version = "REDIS_7_2"\n}}\n')
    assert extract(repo).get("cache:c").props == {"engine": "redis", "size": size}


def test_a_bucket_without_website_is_not_a_static_site():
    # the fixtures' "assets" bucket has no website config
    for fixture in ("gcp_basic", "aws_basic"):
        ids = {n.id for n in extract(FIXTURES / fixture).nodes_at(1)}
        assert "static_site:assets" not in ids


@pytest.mark.parametrize("env, name", [
    ("STRIPE_API_KEY", "stripe"), ("SENDGRID_URL", "sendgrid"), ("GITHUB_TOKEN", "github"),
    ("OPENAI_SECRET_KEY", "openai"), ("MAPBOX_ACCESS_TOKEN", "mapbox"), ("ALGOLIA_API_URL", "algolia"),
    ("SLACK_WEBHOOK", "slack-webhook"),
])
def test_third_party_name_comes_from_the_env_var(env, name):
    from common_ground.providers.common import third_party_name
    assert third_party_name(env) == name


def test_plain_values_that_are_not_urls_are_ignored(repo):
    (repo / "infra").mkdir()
    (repo / "infra" / "main.tf").write_text(
        'resource "google_cloud_run_v2_service" "api" {\n  template {\n    containers {\n'
        '      env {\n        name  = "LOG_LEVEL"\n        value = "debug"\n      }\n'
        '    }\n  }\n}\n'
    )
    g = extract(repo)
    assert [n.id for n in g.nodes_at(1)] == ["service:api"]


def test_static_site_framework_comes_from_its_folder(tmp_path):
    shutil.copytree(FIXTURES / "gcp_basic", tmp_path / "r")
    site = tmp_path / "r" / "sites" / "web"
    (site / "package.json").unlink()
    (site / "index.html").write_text("<!doctype html>\n")
    assert extract(tmp_path / "r").get("static_site:web").props["framework"] == "vanilla"
    (site / "package.json").write_text('{"dependencies": {"vue": "^3"}}')
    assert extract(tmp_path / "r").get("static_site:web").props["framework"] == "vue"
    (site / "package.json").write_text('{"devDependencies": {"vite": "^7", "typescript": "^5"}}')
    assert extract(tmp_path / "r").get("static_site:web").props["framework"] == "vanilla"


def test_fastapi_with_jinja2_serves_ui(tmp_path):
    shutil.copytree(FIXTURES / "gcp_basic", tmp_path / "r")
    (tmp_path / "r" / "services" / "orders" / "pyproject.toml").write_text(
        '[project]\nname = "orders"\ndependencies = ["fastapi", "jinja2"]\n')
    assert extract(tmp_path / "r").get("service:orders").props["ui"] == "ssr"


def test_aws_access_comes_from_the_env_local(tmp_path):
    shutil.copytree(FIXTURES / "aws_basic", tmp_path / "r")
    tf = tmp_path / "r" / "infra" / "services.tf"
    tf.write_text(tf.read_text().replace(
        "DB_CONNECTION = aws_db_instance.main.endpoint",
        'DB_CONNECTION = aws_db_instance.main.endpoint\n    MAIN_DB_ACCESS = "ro"'))
    g = extract(tmp_path / "r")
    links = [r for r in g.relations_from("service:orders") if r.kind == "link" and r.target.startswith("database:")]
    assert links[0].props == {"access": "ro"}
