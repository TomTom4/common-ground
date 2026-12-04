# Common Ground: plan

## Summary

Common Ground is an editor that works with concepts instead of text. It shows any codebase as a C4-style diagram you can drill into, and every edit you make in the diagram becomes a real change to the code.

- **The code is the source of truth.** The diagram is always rebuilt from the code, and edits become precise code changes.
- **Slice 1 covers level 1 only:** services and databases, read from and written to Terraform.
- **It runs as a local web app.** You start it like lavish: `uvx common-ground .` opens the diagram in the browser.
- **The model doesn't depend on any cloud.** `common-ground.toml` records the provider, and provider adapters translate the model to Terraform for that cloud.
- **Edits take one of two paths.** Structural edits are applied by the engine itself, the same way every time. Open-ended edits go to Claude through `common-ground poll`.

- **Theme: Studio in light mode, Graphite in dark mode.** Both share Inter, the layout and the shapes; only the colours change (indigo/teal ↔ lime/violet). The app follows the OS setting and has a toggle. It follows familiar SaaS conventions, so new users feel at home.

Estimate for slice 1: about 2½ weeks of focused work.

## The four levels (target)

| Level | You see | You edit | Code behind |
|---|---|---|---|
| 1. Infra | services, databases, links | add/remove/connect, runtime (FastAPI/Django), DB engine | Terraform |
| 2. Application | inside a service: entrypoints, modules, layers | add a module, an endpoint, a layer | app skeleton |
| 3. Core concepts | ports, adapters, aggregates, entities, value objects, patterns | add a port, an aggregate, an adapter | classes, interfaces |
| 4. Object | one concept's fields, invariants, methods | the object itself | the source of that object |

## Level 1: minimum concepts to be useful

Clicking a node opens an edit panel where you choose its stack. Every choice must be readable back from the code.

**Must have (slice 1)**

| Concept | Stack choices | Read from |
|---|---|---|
| Service | framework: FastAPI / Django; exposure: public / internal; scaling: min/max | Terraform (Cloud Run / ECS) + `services/<name>/pyproject.toml` |
| Database | engine: Postgres / MySQL; size: small / medium / large | Terraform (Cloud SQL / RDS) |
| Link (service → db) | access: read-write / read-only | generated secret + env var + IAM grant |
| Environment (a setting, not a node) | provider: GCP / AWS; region; name | `common-ground.toml` |

**Later (slice 1b, ~1 day each):** Queue/Topic, Object storage, Cache, Frontend, Scheduled job.

Choosing a framework at level 1 creates a minimal service folder (`pyproject.toml`, `main.py`, `Dockerfile`), which pulls a thin piece of level 2 into slice 1.

## Architecture

```
code on disk ──extract──▶ concept graph ──▶ server ──▶ browser (React Flow)
     ▲                                                     │
     └──── engine edit (deterministic) ◀── edit command ◀──┤
     └──── Claude (via `poll`)         ◀── open-ended edit ◀┘
```

| Module | Role |
|---|---|
| `concepts/` | Concept graph. Each node has an id, a kind, a level, its properties and `source_refs` (the file and block it came from). Holds no code text. |
| `config/` | Reads `common-ground.toml` (`provider`, `region`, project settings). On first run, `init` asks which provider to use. |
| `providers/{gcp,aws}/` | Two-way mapping between concepts and Terraform resources, e.g. Service ↔ `google_cloud_run_v2_service`, Database ↔ `google_sql_database_instance`. |
| `extract/terraform.py` | Turns `*.tf` files into the concept graph, using the provider's mapping. |
| `edits/` | Commands (`AddService`, `AddDatabase`, `Link`, `SetStack`, `Remove`), each turned into a patch on the files. Patches keep formatting and leave hand-written code untouched. |
| `server/` | FastAPI app: `GET /graph?level=1`, `POST /edits`, and a WebSocket that pushes graph updates when files change (`watchfiles`). |
| `cli.py` | Commands `open`, `poll`, `reply`, `stop`. Output is designed for agents: stdout carries only the result plus a `next_step`, and errors have typed codes. One background server runs on loopback. |
| `web/` | React + TypeScript + Vite, React Flow for the canvas, Tailwind + shadcn/ui for the UI. Studio (light) and Graphite (dark) are two colour-token sets switched with a `.dark` class. The built files ship inside the Python package. |

### Serving

`uvx common-ground .` starts FastAPI (uvicorn) on 127.0.0.1. It serves the built React app at `/`, the graph at `GET /api/graph`, edits at `POST /api/edits`, and live updates on `WS /api/events`. Users only need `uvx`; Node is used only at build time. In development, `vite dev` proxies to FastAPI.

## Slice 1 steps (TDD: red, then green, then refactor)

Each step starts with a failing test.

1. **Concept graph model** (½ day). Red: build the graph, look up nodes by level, keep ids stable. Green: dataclasses.
2. **Config + `init`** (½ day). Red: parse the toml; a missing provider gives the typed error `PROVIDER_NOT_SET`. Green: config loader and the `init` prompt.
3. **Extraction: Terraform (GCP) + service stack** (2 days). Red: golden fixtures (a `.tf` folder plus `services/*`, and the graph they should produce), covering Service (framework/exposure/scaling), Database (engine/size) and Link (access). Green: parser, GCP mapping, and framework detection from `pyproject.toml`.
4. **Spike: formatting-preserving HCL patching** (1 day). ✅ Done. **Decision: our own splicing** (`hcl_patch.py`). The `python-hcl2` parse tree gives exact character spans for blocks, attributes and values; edits replace or insert raw text there and re-parse to refuse anything that would break the file. Rejected: the `python-hcl2` dict writer (drops comments, changes blank lines), its tree writer (mangles inline comments and indentation), and `hcledit` (an extra Go binary to ship, for no gain). Covered byte for byte: replacing a value (trailing comments kept), adding an attribute (aligned with its group when that group is aligned, placed before nested blocks), creating missing nested blocks, appending and removing blocks (attached comments go too, blank lines stay tidy), and multi-line values.
5. **Engine edits** (3 days). ✅ Done. `AddService`, `AddDatabase`, `Link` (create or change access), `Unlink`, `SetStack`, `Remove`, exposed as `POST /api/edits`. Each edit predicts the resulting graph, writes the files, re-extracts, and rolls every file back on mismatch. The first edit in an empty repo writes `infra/providers.tf`. Link convention: env vars `<DB>_DB_CONNECTION` and `<DB>_DB_ACCESS` (rw/ro). Framework and engine can't change after creation (`IMMUTABLE`); removing a service keeps its code folder.
6. **AWS provider** (1½ days). ✅ Done. Service ↔ `aws_ecs_service` + `aws_ecs_task_definition` + `aws_appautoscaling_target` + `locals { <name>_env = {...} }` (same label); Database ↔ `aws_db_instance`. Exposure = `assign_public_ip`. The AWS and GCP golden fixtures give exactly the same concepts, and one scenario runs every edit on both clouds. `edits.py` no longer knows any cloud: each provider module exposes the same render/patch functions. Hand-written AWS services without an `<name>_env` local are refused with `UNSUPPORTED_LAYOUT`.
7. **Server + file watch** (½ day). ✅ Done. `watchfiles` watches `infra/`, `services/` and `common-ground.toml` (debounced 300 ms, so a burst of saves gives one event) and pushes `{type: graph_changed}` on `WS /api/events`; the canvas refetches and clears stale errors, and reconnects with backoff. Tested with a real server + real WebSocket, and in a real browser by writing a `.tf` file.
8. **Web UI, level 1** (2 days). ✅ Done. "Add" (top bar and empty state) opens a dialog: kind, name, stack. Clicking a card opens a side panel: framework/engine shown read-only, exposure, min/max instances or size, saved as one `set_stack` with only the changed props; links listed with an rw/ro picker and unlink; "link a database" picker; Remove. Dragging from a service's bottom handle to a database's top handle creates an rw link (only service → database is accepted). Refused edits show their typed code where they happened (dialog, panel, or a dismissible banner for drags). Cards are not draggable: positions come from the layout. `scripts/build.sh` builds the UI, then the wheel, and fails if the wheel has no UI; `uvx --from <wheel>` serves it. Tested in Vitest and in a real browser on 2 throwaway repos, checking the `.tf` files on disk.
8b. **Left-to-right layout, static sites, third parties, calls** (about 3 days). ✅ Done. Decided with the user:
    - **Layout:** 3 zones, left to right: *users reach* (exposure alone decides: static sites and public services, in one column, sites on top; internal services are apps), then *apps* in call order (an app sits one column right of its caller), then *data & third-party* (databases, third parties, and future kinds such as queues and caches). Positions stay automatic, computed by ELK (layered, orthogonal routing): links run only in the gaps, never over or under a card, and each link is labelled with the env var that carries it.
    - **Layout, revised (B + max 4, decided with the user after visual review):** 5 panels. The middle row reads left to right: *users reach* (static sites, then the public APIs they call), *apps* in call order, *data* (databases, caches). *Files & messages* (buckets, queues) sit in a full-width band above, *third parties* in a full-width band under. Right = data an app stores, up = files and messages passed between apps, down = the outside world. No column holds more than 4 cards: a fifth starts a new column in the same panel. ELK is gone: it can't mix a horizontal middle row with vertical bands, and libavoid (tried) crashed on an internal assertion. `layout.ts` places cards on a grid and routes each link through lanes (gaps between columns, channels between rows), one lane per link where two would overlap, labels in front of the arrow; a link between two cards side by side is straight when it can be.
    - **Static site** (client-side rendering: HTML/CSS/JS): its own concept. GCP: GCS bucket with `website {}` + CDN; AWS: S3 + CloudFront. Server-side or hybrid rendering stays on the service card, with a "serves UI" badge.
    - **Calls** (app → app, site → app): env var `<APP>_URL` set to the other app's URL, the same convention as DB links.
    - **Third party** (Stripe, SendGrid…): an env var on each app that uses it, backed by a secret in the cloud's vault by default (GCP Secret Manager + `value_source.secret_key_ref`; AWS Secrets Manager + ECS `secrets`). Plain env vars (`STRIPE_URL = "https://…"`) are read too and shown without the lock. Common Ground writes the secret's name, never its value.
    - **Known gaps:** a site's `config.json` written inline (`jsonencode({...})`) is read but not editable (Common Ground writes `jsonencode(local.<site>_config)`); hand-written AWS ECS tasks without a `<name>_secrets` local can't get a third party (`UNSUPPORTED_LAYOUT`); no IAM for reading secrets, no CDN or custom domain in front of the bucket yet.
    - **Site frameworks:** vanilla, React, Vue, in TypeScript by default (Vite; each skeleton installs, type-checks and builds).
    - **Later (asked by the user):** a generic way to set up config (env vars, settings) beyond third parties; choosing a static site's hosting: bucket, or nginx in Docker on a VM.
8c. **Service image** (½ day). ✅ Done. `image` is a service stack prop: the image your CI pushes, set in the Add dialog or the panel (GCP: `containers.image`; AWS: `image` inside the task's `container_definitions`, swapped in place). Without one, a service runs the cloud's sample image and its card says "sample image". Building the image from the generated Dockerfile (CI workflow + registry) is level 2.
9. **CLI and agent loop** (1 day). ✅ Done. One editor per repo (a record in the user cache; a second `open` reuses it). The **Agent** drawer sends a request with the selected card; `common-ground poll` long-polls and prints `request`, `repo`, `about`, `where`, `text`, `next_step`; `common-ground reply <id> "…"` shows under the request (waiting → working → answered, live over the WebSocket). The top bar shows whether an agent is listening. Ctrl-C stops the editor within a second even while an agent polls. Requests live in memory, for as long as the editor runs.

## Level 1 concepts, next (decided with the user)

Each one is read from and written to Terraform on GCP and AWS, linked to apps by an env var, and tested like the rest.

| Order | Concept | Zone | GCP | AWS | Link in code |
|---|---|---|---|---|---|
| 1 | ✅ **Cache** (Redis) | data | Memorystore (`google_redis_instance`) | ElastiCache (`aws_elasticache_cluster`) | `<NAME>_URL` |
| 1 | ✅ **MongoDB** (the NoSQL database for the MVP): engine `mongodb`, sized small/medium/large (M10/M30/M50) | data | MongoDB Atlas in GCP (`mongodbatlas_advanced_cluster`) | MongoDB Atlas in AWS (same resource) | `<NAME>_DB_*`, rw/ro |
| 1 | ✅ **Bucket** (files, uploads), private | data | GCS (`google_storage_bucket`, public access prevented) + `google_storage_bucket_iam_member` on the app's service account | S3 (`aws_s3_bucket` + public access block) + `aws_iam_role_policy` on the app's task role (new services get one) | `<NAME>_BUCKET` + IAM grant, ro/rw |
| 2 | ✅ **Queue** (one consumer per message), native per cloud (decided with the user) | data | Pub/Sub topic + one subscription; IAM publisher / subscriber on the app | SQS; send or receive actions on the app's task role | `<N>_TOPIC` (send) / `<N>_SUBSCRIPTION` (receive) on GCP, `<N>_QUEUE_URL` on AWS; link mode send/receive |
| 2 | ✅ **Worker** (long-running consumer, no URL): props `instances`, `image` | apps | Cloud Run worker pool (`google_cloud_run_v2_worker_pool`) | ECS service, no public IP, fixed `desired_count`, tagged `common-ground = worker` | uses what a service uses (databases, caches, buckets, queues, third parties) and calls services; nothing calls it. Dragging it to a queue makes it receive. Skeleton: `services/<name>/worker.py` |
| 2 | ✅ **Job** (runs to completion, on demand or on a cron schedule in UTC): props `schedule` ("" = on demand), `image` | apps | Cloud Run job (`google_cloud_run_v2_job`); scheduled: Cloud Scheduler job + its service account with `roles/run.invoker` on the job | ECS task definition tagged `common-ground = job` (no service); scheduled: EventBridge Scheduler (`aws_scheduler_schedule`, cron converted to AWS's 6 fields) + a role allowed to run the task | like a worker: uses databases, caches, buckets, queues, third parties, calls services; nothing calls it. Cron: 5 fields, numbers/ranges/lists/steps, a day of month or a weekday but not both (AWS can't). Skeleton: `services/<name>/job.py` |
| 3 | ✅ **Topic** (fan-out: every subscriber gets its own copy) | files & messages | Pub/Sub topic labelled `common-ground = topic`; each subscriber gets its own subscription `<topic>_<app>` + `roles/pubsub.subscriber`; publishers get `roles/pubsub.publisher` | SNS topic; each subscriber gets its own SQS queue `<topic>_<app>`, subscribed with raw delivery, a queue policy letting SNS send, and receive actions on its task role; publishers get `sns:Publish` | link mode publish/subscribe; `<N>_TOPIC` / `<N>_SUBSCRIPTION` on GCP, `<N>_TOPIC_ARN` / `<N>_QUEUE_URL` on AWS; a subscription goes with its link; topics and queues share a name space |
| 4 | ✅ **Domain** (DNS), GCP only: prop `dns_name` | new **Domains & gateways** panel, left of users reach | Cloud DNS zone; a name pointing at a gateway = an A record in the domain's file | not yet (refused: `UNSUPPORTED_PROVIDER`) | record → gateway, prop `host`; pointing again changes the name |
| 4 | ✅ **Gateway** (reverse proxy), GCP only: prop `cdn` | domains & gateways | external HTTPS load balancer (global address labelled `common-ground = gateway`, a serverless NEG + backend service per routed service, a backend bucket per routed site, URL map, HTTP proxy, or HTTPS proxy + managed certificate once a name points at it), Cloud CDN on every backend when `cdn` | not yet (refused) | route → service or static site, prop `path`; "/" takes every path not routed elsewhere, so it comes first and stays while other routes exist; an internal service behind it gets ingress "internal + load balancer". Its file is written whole; a hand-edited one is refused |
| 5 | ✅ **API gateway**, GCP only: props `keys` (default on), `quota` (requests/min per key, 0 = no limit; needs keys) | domains & gateways | API Gateway (beta provider: `google_beta.tf` comes with the first, goes with the last); routes in a `locals` map, the OpenAPI document built from it (`x-google-backend`, API key security, `x-google-quota`); its own service account, the only one allowed to invoke the services behind it | not yet (refused) | route → service, prop `path`; an internal service behind it takes traffic from anywhere but only from the gateway, a `common-ground-exposure = internal` label keeps it internal. Auth with JWTs (Firebase, Auth0…) later |

- Canvas: the last column holds two panels, **Data** on top (databases, caches, and the data concepts above), **Third parties** under it.
- Model the **role**, not the product: Redis can back a Cache or a Queue.
- MongoDB runs on Atlas on both clouds, so the same driver and code work everywhere (decided with the user: Firestore and DynamoDB hid that they are used differently). Atlas has its own Terraform provider: the first MongoDB adds `infra/atlas.tf` (provider + `atlas_project_id`) and joins the module's one `required_providers` block; the last one removes both.
- `terraform validate` on everything Common Ground generates, both clouds: `CG_TF_VALIDATE=1 uv run pytest tests/test_terraform_validate.py` (downloads the providers).
- Every card names the real product behind it (Cloud Run, RDS, Atlas, Cloud Storage website, key in Secret Manager…), read from its Terraform resource.
- Known gaps: no database user or network access list for Atlas yet; no IAM yet for apps to reach Cloud SQL / RDS; the link is the env vars only.
- Known gaps: a hand-written AWS task without `task_role_arn` can't get a bucket (`UNSUPPORTED_LAYOUT`).
- e2e drags used to be flaky: they read handle positions while the canvas was still re-laying out; they now wait for it to settle (5/5 green).
- RabbitMQ: managed on AWS (Amazon MQ) only; on GCP it is a self-hosted service or a third party (CloudAMQP).
- Kafka later: heavier, and Pub/Sub covers most apps.
- Who may call a Cloud Run service (GCP): anyone (`allUsers` invoker, `<name>_public`) when it is public or behind a gateway, since the load balancer doesn't sign its requests; ingress still limits where traffic comes from. Internal services, and those behind an API gateway only, keep IAM: only granted accounts call them.
- Gateway and exposure: a service behind a gateway can stay internal (ingress "internal + load balancer"); public still means users reach it directly.
- New concepts are GCP only for now (decided with the user): each provider module declares `KINDS`, edits refuse the others with `UNSUPPORTED_PROVIDER`, the UI offers only what `/api/config` lists.

## After slice 1

- Level 2: detect FastAPI or Django and generate a service skeleton.
- Level 3: recognise DDD and hexagonal concepts (naming, base classes, folders, with annotations as a fallback). Python first, then other languages through tree-sitter.
- Level 4: object view and editor.
