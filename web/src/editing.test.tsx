import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "./App";

const HELLO = "us-docker.pkg.dev/cloudrun/container/hello";
const CONFIG = { repo: "demo", provider: "gcp", region: "europe-west1", placeholder_image: HELLO };
let config: Record<string, unknown> = CONFIG;
const EMPTY = { level: 1, nodes: [], relations: [] };
const FULL = {
  level: 1,
  nodes: [
    { id: "database:analytics", kind: "database", name: "analytics", props: { engine: "mysql", size: "small" }, source_refs: [] },
    { id: "database:main", kind: "database", name: "main", props: { engine: "postgres", size: "medium" }, source_refs: [] },
    { id: "database:events", kind: "database", name: "events", props: { engine: "mongodb", size: "small" }, source_refs: [] },
    {
      id: "service:orders",
      kind: "service",
      name: "orders",
      props: { framework: "fastapi", exposure: "public", min_instances: 1, max_instances: 10, image: "europe-docker.pkg.dev/acme/orders:1.4.2" },
      source_refs: [],
    },
  ],
  relations: [{ kind: "link", source: "service:orders", target: "database:main", props: { access: "rw" } }],
};
const OK = { created: [], changed: [], deleted: [], notes: [] };

let graph: unknown;
let editReply: { status: number; body: unknown };
let edits: unknown[];

beforeEach(() => {
  graph = EMPTY;
  config = CONFIG;
  editReply = { status: 200, body: OK };
  edits = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/edits") {
        edits.push(JSON.parse(String(init?.body)));
        return new Response(JSON.stringify(editReply.body), { status: editReply.status });
      }
      const body = url === "/api/config" ? config : graph;
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
});

afterEach(() => vi.unstubAllGlobals());

const user = () => userEvent.setup();

async function openAddDialog() {
  const u = user();
  await u.click(await screen.findByRole("button", { name: /add a service or a database/i }));
  return { u, dialog: screen.getByRole("dialog", { name: "New concept" }) };
}

// --- adding ---------------------------------------------------------------

test("empty repo: add a database", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "Database" }));
  await u.type(within(dialog).getByLabelText("Name"), "cache");
  await u.selectOptions(within(dialog).getByLabelText("Engine"), "postgres");
  await u.selectOptions(within(dialog).getByLabelText("Size"), "small");

  graph = { ...EMPTY, nodes: [{ id: "database:cache", kind: "database", name: "cache", props: { engine: "postgres", size: "small" }, source_refs: [] }] };
  await u.click(within(dialog).getByRole("button", { name: "Create" }));

  expect(edits).toEqual([{ op: "add_database", name: "cache", engine: "postgres", size: "small" }]);
  expect(await screen.findByText("Postgres · small")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("add a MongoDB database: sized like the others", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "Database" }));
  await u.type(within(dialog).getByLabelText("Name"), "events");
  await u.selectOptions(within(dialog).getByLabelText("Engine"), "mongodb");
  await u.selectOptions(within(dialog).getByLabelText("Size"), "medium");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));
  expect(edits).toEqual([{ op: "add_database", name: "events", engine: "mongodb", size: "medium" }]);
});

test("add a service with its stack and scaling", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  // Service is the default kind
  await u.type(within(dialog).getByLabelText("Name"), "billing");
  await u.selectOptions(within(dialog).getByLabelText("Framework"), "django");
  await u.selectOptions(within(dialog).getByLabelText("Exposure"), "public");
  await u.clear(within(dialog).getByLabelText("Max instances"));
  await u.type(within(dialog).getByLabelText("Max instances"), "5");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));

  expect(edits).toEqual([
    { op: "add_service", name: "billing", framework: "django", exposure: "public", min_instances: 0, max_instances: 5 },
  ]);
});

test("a refused add keeps the dialog open and shows the typed error", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.type(within(dialog).getByLabelText("Name"), "Bad Name");
  editReply = { status: 422, body: { error: "INVALID_NAME", message: "'Bad Name': use lowercase letters, digits and -" } };
  await u.click(within(dialog).getByRole("button", { name: "Create" }));

  expect(await within(dialog).findByText("INVALID_NAME")).toBeInTheDocument();
  expect(within(dialog).getByText(/use lowercase letters/)).toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "New concept" })).toBeInTheDocument();
});

test("the add button is also in the top bar when the canvas is not empty", async () => {
  graph = FULL;
  render(<App />);
  await screen.findByText("orders");
  await user().click(screen.getByRole("button", { name: "Add" }));
  expect(screen.getByRole("dialog", { name: "New concept" })).toBeInTheDocument();
});

// --- editing a service ----------------------------------------------------

async function openPanel(name: string) {
  graph = FULL;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText(name));
  return { u, panel: screen.getByRole("complementary", { name: `Edit ${name}` }) };
}

test("clicking a service opens its panel; the framework is read-only", async () => {
  const { panel } = await openPanel("orders");
  expect(within(panel).getByText("FastAPI")).toBeInTheDocument();
  expect(within(panel).queryByLabelText("Framework")).not.toBeInTheDocument();
  expect(within(panel).getByLabelText("Exposure")).toHaveValue("public");
  expect(within(panel).getByLabelText("Min instances")).toHaveValue(1);
  expect(within(panel).getByLabelText("Max instances")).toHaveValue(10);
});

test("saving a service sends only the changed stack props", async () => {
  const { u, panel } = await openPanel("orders");
  const save = within(panel).getByRole("button", { name: "Save" });
  expect(save).toBeDisabled();

  await u.selectOptions(within(panel).getByLabelText("Exposure"), "internal");
  await u.clear(within(panel).getByLabelText("Max instances"));
  await u.type(within(panel).getByLabelText("Max instances"), "4");
  await u.click(save);

  expect(edits).toEqual([{ op: "set_stack", node_id: "service:orders", props: { exposure: "internal", max_instances: 4 } }]);
});

test("a link's access can be changed, and it can be unlinked", async () => {
  const { u, panel } = await openPanel("orders");
  const links = within(panel).getByRole("list", { name: "Databases" });
  await u.selectOptions(within(links).getByLabelText("Access to main"), "ro");
  await u.click(within(links).getByRole("button", { name: "Unlink main" }));

  expect(edits).toEqual([
    { op: "link", service: "orders", database: "main", access: "ro" },
    { op: "unlink", service: "orders", database: "main" },
  ]);
});

test("a service can be linked to a database it does not use yet", async () => {
  const { u, panel } = await openPanel("orders");
  const pick = within(panel).getByLabelText("Link a database");
  expect(within(pick).queryByRole("option", { name: "main" })).not.toBeInTheDocument();
  await u.selectOptions(pick, "analytics");
  await u.selectOptions(within(panel).getByLabelText("New link access"), "ro");
  await u.click(within(panel).getByRole("button", { name: "Link" }));

  expect(edits).toEqual([{ op: "link", service: "orders", database: "analytics", access: "ro" }]);
});

test("remove sends the edit and closes the panel", async () => {
  const { u, panel } = await openPanel("orders");
  graph = { ...FULL, nodes: FULL.nodes.filter((n) => n.id !== "service:orders"), relations: [] };
  await u.click(within(panel).getByRole("button", { name: "Remove orders" }));

  expect(edits).toEqual([{ op: "remove", node_id: "service:orders" }]);
  await vi.waitFor(() => expect(screen.queryByRole("complementary")).not.toBeInTheDocument());
});

// --- editing a database ---------------------------------------------------

test("a database panel edits the size; the engine is read-only", async () => {
  const { u, panel } = await openPanel("main");
  expect(within(panel).getByText("Postgres")).toBeInTheDocument();
  expect(within(panel).queryByLabelText("Engine")).not.toBeInTheDocument();
  await u.selectOptions(within(panel).getByLabelText("Size"), "large");
  await u.click(within(panel).getByRole("button", { name: "Save" }));

  expect(edits).toEqual([{ op: "set_stack", node_id: "database:main", props: { size: "large" } }]);
});

test("a refused edit shows its code in the panel", async () => {
  const { u, panel } = await openPanel("main");
  editReply = { status: 422, body: { error: "IN_USE", message: "database:main is used by service:orders; unlink it first" } };
  await u.click(within(panel).getByRole("button", { name: "Remove main" }));

  expect(await within(panel).findByText("IN_USE")).toBeInTheDocument();
  expect(within(panel).getByText(/unlink it first/)).toBeInTheDocument();
});

test("closing the panel deselects", async () => {
  const { u, panel } = await openPanel("main");
  await u.click(within(panel).getByRole("button", { name: "Close" }));
  expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
});

// --- static sites, calls, third parties --------------------------------------

const APPS = {
  level: 1,
  nodes: [
    { id: "service:billing", kind: "service", name: "billing", props: { framework: "django", exposure: "internal", min_instances: 0, max_instances: 3, ui: "ssr" }, source_refs: [] },
    { id: "service:orders", kind: "service", name: "orders", props: { framework: "fastapi", exposure: "public", min_instances: 1, max_instances: 10, ui: "none" }, source_refs: [] },
    { id: "service:pricing", kind: "service", name: "pricing", props: { framework: "fastapi", exposure: "internal", min_instances: 0, max_instances: 3, ui: "none" }, source_refs: [] },
    { id: "static_site:web", kind: "static_site", name: "web", props: { framework: "react" }, source_refs: [] },
    { id: "third_party:stripe", kind: "third_party", name: "stripe", props: {}, source_refs: [{ path: "infra/secrets.tf", address: "google_secret_manager_secret.stripe_api_key" }] },
  ],
  relations: [
    { kind: "call", source: "static_site:web", target: "service:orders", props: { env: ["ORDERS_URL"] } },
    { kind: "call", source: "service:orders", target: "service:billing", props: { env: ["BILLING_URL"] } },
    { kind: "use", source: "service:billing", target: "third_party:stripe", props: { env: ["STRIPE_API_KEY"], secret: true } },
  ],
};

async function openApps(name: string) {
  graph = APPS;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText(name));
  return { u, panel: screen.getByRole("complementary", { name: `Edit ${name}` }) };
}

test("add a static site with its framework", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "Static site" }));
  await u.type(within(dialog).getByLabelText("Name"), "web");
  const framework = within(dialog).getByLabelText("Framework");
  expect([...(framework as HTMLSelectElement).options].map((o) => o.text)).toEqual(["Vanilla", "React", "Vue"]);
  expect(within(dialog).getByText(/TypeScript/)).toBeInTheDocument();
  await u.selectOptions(framework, "vue");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));
  expect(edits).toEqual([{ op: "add_static_site", name: "web", framework: "vue" }]);
});

test("a service that renders HTML shows a serves UI badge", async () => {
  graph = APPS;
  render(<App />);
  const billing = (await screen.findByText("billing")).closest("[role=button]")!;
  expect(within(billing as HTMLElement).getByText("serves UI")).toBeInTheDocument();
  const orders = screen.getByText("orders").closest("[role=button]")!;
  expect(within(orders as HTMLElement).queryByText("serves UI")).not.toBeInTheDocument();
});

test("a service lists the apps it calls; stop calling one, call another", async () => {
  const { u, panel } = await openApps("orders");
  const calls = within(panel).getByRole("list", { name: "Calls" });
  expect(within(calls).getByText("BILLING_URL")).toBeInTheDocument();
  // a called app is not a database
  const dbs = within(panel).getByRole("list", { name: "Databases" });
  expect(within(dbs).queryByText("billing")).not.toBeInTheDocument();
  await u.click(within(calls).getByRole("button", { name: "Stop calling billing" }));

  const pick = within(panel).getByLabelText("Call an app");
  // not itself, not an app it already calls
  expect(within(pick).queryByRole("option", { name: "orders" })).not.toBeInTheDocument();
  expect(within(pick).queryByRole("option", { name: "billing" })).not.toBeInTheDocument();
  await u.selectOptions(pick, "service:pricing");
  await u.click(within(panel).getByRole("button", { name: "Call" }));

  expect(edits).toEqual([
    { op: "uncall", source: "service:orders", target: "service:billing" },
    { op: "call", source: "service:orders", target: "service:pricing" },
  ]);
});

test("a service lists its third parties; drop one, use a new one", async () => {
  const { u, panel } = await openApps("billing");
  const tps = within(panel).getByRole("list", { name: "Third parties" });
  expect(within(tps).getByText("STRIPE_API_KEY")).toBeInTheDocument();
  await u.click(within(tps).getByRole("button", { name: "Stop using stripe" }));
  expect(within(panel).getByLabelText("Third party")).toHaveAttribute("placeholder", "ex: stripe");
  await u.type(within(panel).getByLabelText("Third party"), "sendgrid");
  await u.click(within(panel).getByRole("button", { name: "Use" }));

  expect(edits).toEqual([
    { op: "drop_third_party", service: "billing", third_party: "stripe" },
    { op: "use_third_party", service: "billing", third_party: "sendgrid" },
  ]);
});

test("a static site panel: framework read-only, calls, no stack to save", async () => {
  const { u, panel } = await openApps("web");
  expect(within(panel).getByText("React")).toBeInTheDocument();
  expect(within(panel).queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
  await u.selectOptions(within(panel).getByLabelText("Call an app"), "service:pricing");
  await u.click(within(panel).getByRole("button", { name: "Call" }));
  expect(edits).toEqual([{ op: "call", source: "static_site:web", target: "service:pricing" }]);
});

test("a third party panel lists who uses it; remove drops it everywhere", async () => {
  const { u, panel } = await openApps("stripe");
  const users = within(panel).getByRole("list", { name: "Used by" });
  expect(within(users).getByText("billing")).toBeInTheDocument();
  expect(within(panel).getByText(/not managed/i)).toBeInTheDocument();
  await u.click(within(panel).getByRole("button", { name: "Remove stripe" }));
  expect(edits).toEqual([{ op: "remove", node_id: "third_party:stripe" }]);
});

// --- service image ----------------------------------------------------------------

test("add a service with the image its CI pushes", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  const field = within(dialog).getByLabelText("Image");
  expect(field).toHaveAttribute("placeholder", expect.stringMatching(/^ex: /));
  await u.type(within(dialog).getByLabelText("Name"), "billing");
  await u.type(field, "europe-docker.pkg.dev/acme/billing:2.0.0");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));
  expect(edits).toEqual([{
    op: "add_service", name: "billing", framework: "fastapi", exposure: "internal",
    min_instances: 0, max_instances: 3, image: "europe-docker.pkg.dev/acme/billing:2.0.0",
  }]);
});

test("change a service's image from its panel", async () => {
  const { u, panel } = await openPanel("orders");
  const field = within(panel).getByLabelText("Image");
  expect(field).toHaveValue("europe-docker.pkg.dev/acme/orders:1.4.2");
  await u.clear(field);
  await u.type(field, "europe-docker.pkg.dev/acme/orders:1.5.0");
  await u.click(within(panel).getByRole("button", { name: "Save" }));
  expect(edits).toEqual([{ op: "set_stack", node_id: "service:orders", props: { image: "europe-docker.pkg.dev/acme/orders:1.5.0" } }]);
});

test("a service still on the sample image is flagged on its card and in its panel", async () => {
  graph = {
    ...FULL,
    nodes: FULL.nodes.map((n) => (n.id === "service:orders" ? { ...n, props: { ...n.props, image: HELLO } } : n)),
  };
  render(<App />);
  const card = (await screen.findByText("orders")).closest("[role=button]") as HTMLElement;
  expect(within(card).getByText("sample image")).toBeInTheDocument();
  await user().click(card);
  const panel = screen.getByRole("complementary", { name: "Edit orders" });
  expect(within(panel).getByText(/runs the cloud's sample image/i)).toBeInTheDocument();
});

test("a service with its own image has no flag", async () => {
  graph = FULL;
  render(<App />);
  const card = (await screen.findByText("orders")).closest("[role=button]") as HTMLElement;
  expect(within(card).queryByText("sample image")).not.toBeInTheDocument();
});

// --- cache ----------------------------------------------------------------------

const CACHES = {
  level: 1,
  nodes: [
    { id: "cache:sessions", kind: "cache", name: "sessions", props: { engine: "redis", size: "small" }, source_refs: [] },
    { id: "cache:hot", kind: "cache", name: "hot", props: { engine: "redis", size: "medium" }, source_refs: [] },
    { id: "service:orders", kind: "service", name: "orders", props: { framework: "fastapi", exposure: "public", min_instances: 1, max_instances: 3, image: "x/o:1" }, source_refs: [] },
  ],
  relations: [{ kind: "link", source: "service:orders", target: "cache:sessions", props: { env: ["SESSIONS_URL"] } }],
};

async function openCaches(name: string) {
  graph = CACHES;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText(name));
  return { u, panel: screen.getByRole("complementary", { name: `Edit ${name}` }) };
}

test("add a cache with its size", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "Cache" }));
  await u.type(within(dialog).getByLabelText("Name"), "sessions");
  await u.selectOptions(within(dialog).getByLabelText("Size"), "medium");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));
  expect(edits).toEqual([{ op: "add_cache", name: "sessions", size: "medium" }]);
});

test("a cache card shows its engine and size", async () => {
  graph = CACHES;
  render(<App />);
  expect(await screen.findByText("Redis · small")).toBeInTheDocument();
});

test("a cache panel: engine read-only, size editable, who uses it", async () => {
  const { u, panel } = await openCaches("sessions");
  expect(within(panel).getByText("Redis")).toBeInTheDocument();
  expect(within(within(panel).getByRole("list", { name: "Used by" })).getByText("orders")).toBeInTheDocument();
  await u.selectOptions(within(panel).getByLabelText("Size"), "large");
  await u.click(within(panel).getByRole("button", { name: "Save" }));
  expect(edits).toEqual([{ op: "set_stack", node_id: "cache:sessions", props: { size: "large" } }]);
});

test("a service lists its caches; stop using one, link another", async () => {
  const { u, panel } = await openCaches("orders");
  const caches = within(panel).getByRole("list", { name: "Caches" });
  expect(within(caches).getByText("SESSIONS_URL")).toBeInTheDocument();
  await u.click(within(caches).getByRole("button", { name: "Stop using sessions" }));
  await u.selectOptions(within(panel).getByLabelText("Link a cache"), "hot");
  await u.click(within(panel).getByRole("button", { name: "Link cache" }));
  expect(edits).toEqual([
    { op: "unlink_cache", service: "orders", cache: "sessions" },
    { op: "link_cache", service: "orders", cache: "hot" },
  ]);
  // a cache is not a database
  expect(within(within(panel).getByRole("list", { name: "Databases" })).queryByText("sessions")).not.toBeInTheDocument();
});

// --- bucket ---------------------------------------------------------------------

const BUCKETS = {
  level: 1,
  nodes: [
    { id: "bucket:uploads", kind: "bucket", name: "uploads", props: {}, source_refs: [] },
    { id: "bucket:exports", kind: "bucket", name: "exports", props: {}, source_refs: [] },
    { id: "service:orders", kind: "service", name: "orders", props: { framework: "fastapi", exposure: "public", min_instances: 1, max_instances: 3, image: "x/o:1" }, source_refs: [] },
  ],
  relations: [{ kind: "link", source: "service:orders", target: "bucket:uploads", props: { access: "ro", env: ["UPLOADS_BUCKET"] } }],
};

async function openBuckets(name: string) {
  graph = BUCKETS;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText(name));
  return { u, panel: screen.getByRole("complementary", { name: `Edit ${name}` }) };
}

test("add a bucket: just a name", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "Bucket" }));
  await u.type(within(dialog).getByLabelText("Name"), "uploads");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));
  expect(edits).toEqual([{ op: "add_bucket", name: "uploads" }]);
});

test("a bucket card says it is private; its panel lists who uses it", async () => {
  const { panel } = await openBuckets("uploads");
  expect(screen.getAllByText("Bucket · private").length).toBe(2);
  expect(within(within(panel).getByRole("list", { name: "Used by" })).getByText("orders")).toBeInTheDocument();
  expect(within(panel).queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
});

test("a service lists its buckets: change access, unlink, link another", async () => {
  const { u, panel } = await openBuckets("orders");
  const buckets = within(panel).getByRole("list", { name: "Buckets" });
  await u.selectOptions(within(buckets).getByLabelText("Access to uploads"), "rw");
  await u.click(within(buckets).getByRole("button", { name: "Unlink uploads" }));
  await u.selectOptions(within(panel).getByLabelText("Link a bucket"), "exports");
  await u.selectOptions(within(panel).getByLabelText("New bucket access"), "ro");
  await u.click(within(panel).getByRole("button", { name: "Link bucket" }));
  expect(edits).toEqual([
    { op: "link_bucket", service: "orders", bucket: "uploads", access: "rw" },
    { op: "unlink_bucket", service: "orders", bucket: "uploads" },
    { op: "link_bucket", service: "orders", bucket: "exports", access: "ro" },
  ]);
  expect(within(within(panel).getByRole("list", { name: "Databases" })).queryByText("uploads")).not.toBeInTheDocument();
});

// --- the real product behind each card ---------------------------------------------

const ref = (address: string) => [{ path: "infra/x.tf", address }];
const PRODUCTS = {
  level: 1,
  nodes: [
    { id: "service:api", kind: "service", name: "api", props: { framework: "fastapi", exposure: "internal", image: "x/a:1" }, source_refs: ref("google_cloud_run_v2_service.api") },
    { id: "database:main", kind: "database", name: "main", props: { engine: "postgres", size: "small" }, source_refs: ref("aws_db_instance.main") },
    { id: "database:events", kind: "database", name: "events", props: { engine: "mongodb", size: "small" }, source_refs: ref("mongodbatlas_advanced_cluster.events") },
    { id: "static_site:web", kind: "static_site", name: "web", props: { framework: "react" }, source_refs: ref("google_storage_bucket.web") },
    { id: "bucket:uploads", kind: "bucket", name: "uploads", props: {}, source_refs: ref("aws_s3_bucket.uploads") },
    { id: "third_party:stripe", kind: "third_party", name: "stripe", props: {}, source_refs: ref("google_secret_manager_secret.stripe_api_key") },
  ],
  relations: [],
};

test("each card names the real product behind it, read from its Terraform resource", async () => {
  graph = PRODUCTS;
  render(<App />);
  const card = async (name: string) => (await screen.findByText(name)).closest("[role=button]") as HTMLElement;
  expect(within(await card("api")).getByText("Cloud Run")).toBeInTheDocument();
  expect(within(await card("main")).getByText("RDS")).toBeInTheDocument();
  expect(within(await card("events")).getByText("MongoDB · small")).toBeInTheDocument();
  expect(within(await card("events")).getByText("Atlas")).toBeInTheDocument();
  expect(within(await card("web")).getByText("Cloud Storage website")).toBeInTheDocument();
  expect(within(await card("uploads")).getByText("S3")).toBeInTheDocument();
  expect(within(await card("stripe")).getByText("key in Secret Manager")).toBeInTheDocument();
});

// --- queue ----------------------------------------------------------------------

const QUEUES = {
  level: 1,
  nodes: [
    { id: "queue:jobs", kind: "queue", name: "jobs", props: {}, source_refs: [{ path: "infra/jobs_queue.tf", address: "google_pubsub_topic.jobs" }] },
    { id: "queue:mails", kind: "queue", name: "mails", props: {}, source_refs: [] },
    { id: "service:orders", kind: "service", name: "orders", props: { framework: "fastapi", exposure: "public", min_instances: 1, max_instances: 3, image: "x/o:1" }, source_refs: [] },
  ],
  relations: [{ kind: "link", source: "service:orders", target: "queue:jobs", props: { mode: "send", env: ["JOBS_TOPIC"] } }],
};

test("add a queue: just a name", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "Queue" }));
  await u.type(within(dialog).getByLabelText("Name"), "jobs");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));
  expect(edits).toEqual([{ op: "add_queue", name: "jobs" }]);
});

test("a queue card shows its product; its panel lists who uses it", async () => {
  graph = QUEUES;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText("jobs"));
  const panel = screen.getByRole("complementary", { name: "Edit jobs" });
  expect(screen.getByText("Pub/Sub")).toBeInTheDocument();
  expect(within(within(panel).getByRole("list", { name: "Used by" })).getByText("orders")).toBeInTheDocument();
});

test("a service lists its queues: switch to receive, unlink, link another", async () => {
  graph = QUEUES;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText("orders"));
  const panel = screen.getByRole("complementary", { name: "Edit orders" });
  const queues = within(panel).getByRole("list", { name: "Queues" });
  await u.selectOptions(within(queues).getByLabelText("Mode for jobs"), "receive");
  await u.click(within(queues).getByRole("button", { name: "Unlink jobs" }));
  await u.selectOptions(within(panel).getByLabelText("Link a queue"), "mails");
  await u.selectOptions(within(panel).getByLabelText("New queue mode"), "receive");
  await u.click(within(panel).getByRole("button", { name: "Link queue" }));
  expect(edits).toEqual([
    { op: "link_queue", service: "orders", queue: "jobs", mode: "receive" },
    { op: "unlink_queue", service: "orders", queue: "jobs" },
    { op: "link_queue", service: "orders", queue: "mails", mode: "receive" },
  ]);
});

// --- topic (fan-out) -------------------------------------------------------------

const TOPICS = {
  level: 1,
  nodes: [
    { id: "topic:orders", kind: "topic", name: "orders", props: {}, source_refs: [{ path: "infra/orders_topic.tf", address: "aws_sns_topic.orders" }] },
    { id: "topic:signups", kind: "topic", name: "signups", props: {}, source_refs: [] },
    { id: "service:shop", kind: "service", name: "shop", props: { framework: "fastapi", exposure: "public", min_instances: 1, max_instances: 3, image: "x/s:1" }, source_refs: [] },
  ],
  relations: [{ kind: "link", source: "service:shop", target: "topic:orders", props: { mode: "publish", env: ["ORDERS_TOPIC_ARN"] } }],
};

test("add a topic: just a name", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "Topic" }));
  await u.type(within(dialog).getByLabelText("Name"), "orders");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));
  expect(edits).toEqual([{ op: "add_topic", name: "orders" }]);
});

test("a topic card says it fans out and shows its product; its panel lists who uses it", async () => {
  graph = TOPICS;
  render(<App />);
  const u = user();
  const orders = (await screen.findByText("orders")).closest("[role=button]") as HTMLElement;
  expect(within(orders).getByText("Topic · fan-out")).toBeInTheDocument();
  expect(within(orders).getByText("SNS")).toBeInTheDocument();
  await u.click(await screen.findByText("orders"));
  const panel = screen.getByRole("complementary", { name: "Edit orders" });
  expect(within(within(panel).getByRole("list", { name: "Used by" })).getByText("shop")).toBeInTheDocument();
});

test("a service lists its topics, one row per mode: unlink one mode, add the other", async () => {
  graph = TOPICS;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText("shop"));
  const panel = screen.getByRole("complementary", { name: "Edit shop" });
  const topics = within(panel).getByRole("list", { name: "Topics" });
  expect(within(topics).getByText("publish")).toBeInTheDocument();
  expect(within(topics).queryByLabelText("Mode for orders")).toBeNull(); // a mode is a link of its own, not a switch
  await u.click(within(topics).getByRole("button", { name: "Unlink orders publish" }));
  // orders still has a free mode: subscribe is the only one offered
  await u.selectOptions(within(panel).getByLabelText("Link a topic"), "orders");
  const mode = within(panel).getByLabelText("New topic mode") as HTMLSelectElement;
  expect([...mode.options].map((o) => o.value)).toEqual(["subscribe"]);
  await u.click(within(panel).getByRole("button", { name: "Link topic" }));
  await u.selectOptions(within(panel).getByLabelText("Link a topic"), "signups");
  await u.selectOptions(within(panel).getByLabelText("New topic mode"), "subscribe");
  await u.click(within(panel).getByRole("button", { name: "Link topic" }));
  expect(edits).toEqual([
    { op: "unlink_topic", service: "shop", topic: "orders", mode: "publish" },
    { op: "link_topic", service: "shop", topic: "orders", mode: "subscribe" },
    { op: "link_topic", service: "shop", topic: "signups", mode: "subscribe" },
  ]);
});

test("a topic card has two drop points: publish on its left, subscribe on its right", async () => {
  graph = TOPICS;
  render(<App />);
  const orders = (await screen.findByText("orders")).closest("[role=button]") as HTMLElement;
  const handles = [...orders.querySelectorAll(".react-flow__handle")];
  expect(handles.map((h) => [h.getAttribute("data-handleid"), h.getAttribute("data-handlepos")])).toEqual([
    ["publish", "left"],
    ["subscribe", "right"],
  ]);
  expect(handles.map((h) => h.getAttribute("title"))).toEqual(["Drop here to publish", "Drop here to subscribe"]);
});

// --- edge: gateway and domain ---------------------------------------------------

const EDGE = {
  level: 1,
  nodes: [
    { id: "gateway:front", kind: "gateway", name: "front", props: { cdn: true }, source_refs: [{ path: "infra/front_gateway.tf", address: "google_compute_global_address.front" }] },
    { id: "domain:shop", kind: "domain", name: "shop", props: { dns_name: "example.com" }, source_refs: [{ path: "infra/shop_domain.tf", address: "google_dns_managed_zone.shop" }] },
    { id: "static_site:web", kind: "static_site", name: "web", props: { framework: "react" }, source_refs: [] },
    { id: "service:api", kind: "service", name: "api", props: { framework: "fastapi", exposure: "internal", min_instances: 0, max_instances: 3, image: "x/a:1" }, source_refs: [] },
  ],
  relations: [
    { kind: "route", source: "gateway:front", target: "static_site:web", props: { path: "/" } },
    { kind: "record", source: "domain:shop", target: "gateway:front", props: { host: "www.example.com" } },
  ],
};

test("add a gateway, with the CDN on", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "Gateway" }));
  await u.type(within(dialog).getByLabelText("Name"), "front");
  await u.selectOptions(within(dialog).getByLabelText("CDN"), "on");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));
  expect(edits).toEqual([{ op: "add_gateway", name: "front", cdn: true }]);
});

test("add a domain: a name and its DNS name", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "Domain" }));
  await u.type(within(dialog).getByLabelText("Name"), "shop");
  await u.type(within(dialog).getByLabelText("DNS name"), "example.com");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));
  expect(edits).toEqual([{ op: "add_domain", name: "shop", dns_name: "example.com" }]);
});

test("a cloud offers only the concepts it supports", async () => {
  config = { ...CONFIG, provider: "aws", kinds: ["service", "database", "static_site", "cache", "bucket", "queue", "topic", "worker", "job"] };
  render(<App />);
  const { dialog } = await openAddDialog();
  expect(within(dialog).getByRole("radio", { name: "Service" })).toBeInTheDocument();
  expect(within(dialog).queryByRole("radio", { name: "Gateway" })).toBeNull();
  expect(within(dialog).queryByRole("radio", { name: "Domain" })).toBeNull();
});

test("gateway and domain cards say what they are and the product behind them", async () => {
  graph = EDGE;
  render(<App />);
  const card = async (name: string) => (await screen.findByText(name)).closest("[role=button]") as HTMLElement;
  expect(within(await card("front")).getByText("Gateway · CDN on")).toBeInTheDocument();
  expect(within(await card("front")).getByText("HTTPS load balancer")).toBeInTheDocument();
  expect(within(await card("shop")).getByText("Domain · example.com")).toBeInTheDocument();
  expect(within(await card("shop")).getByText("Cloud DNS")).toBeInTheDocument();
});

test("a gateway panel: switch the CDN off, unroute, route a path to an app", async () => {
  graph = EDGE;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText("front"));
  const panel = screen.getByRole("complementary", { name: "Edit front" });
  await u.selectOptions(within(panel).getByLabelText("CDN"), "off");
  await u.click(within(panel).getByRole("button", { name: "Save" }));
  const routes = within(panel).getByRole("list", { name: "Routes" });
  expect(within(routes).getByText("/")).toBeInTheDocument();
  await u.click(within(routes).getByRole("button", { name: "Unroute web" }));
  await u.selectOptions(within(panel).getByLabelText("Route to"), "service:api");
  await u.clear(within(panel).getByLabelText("Path"));
  await u.type(within(panel).getByLabelText("Path"), "/api");
  await u.click(within(panel).getByRole("button", { name: "Route" }));
  expect(within(within(panel).getByRole("list", { name: "Pointed at by" })).getByText("www.example.com")).toBeInTheDocument();
  expect(edits).toEqual([
    { op: "set_stack", node_id: "gateway:front", props: { cdn: false } },
    { op: "unroute", gateway: "front", target: "static_site:web" },
    { op: "route", gateway: "front", target: "service:api", path: "/api" },
  ]);
});

test("a domain panel: its names, unpoint one, point another at a gateway", async () => {
  graph = EDGE;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText("shop"));
  const panel = screen.getByRole("complementary", { name: "Edit shop" });
  expect(within(panel).getByText("example.com")).toBeInTheDocument();
  const names = within(panel).getByRole("list", { name: "Names" });
  await u.click(within(names).getByRole("button", { name: "Unpoint www.example.com" }));
  await u.type(within(panel).getByLabelText("Subdomain"), "api");
  await u.selectOptions(within(panel).getByLabelText("Point at"), "front");
  await u.click(within(panel).getByRole("button", { name: "Point" }));
  expect(edits).toEqual([
    { op: "unpoint_domain", domain: "shop", gateway: "front" },
    { op: "point_domain", domain: "shop", gateway: "front", subdomain: "api" },
  ]);
});

// --- API gateway ------------------------------------------------------------------

const APIS = {
  level: 1,
  nodes: [
    { id: "api_gateway:public", kind: "api_gateway", name: "public", props: { keys: true, quota: 600 }, source_refs: [{ path: "infra/public_api_gateway.tf", address: "google_api_gateway_api.public" }] },
    { id: "service:orders", kind: "service", name: "orders", props: { framework: "fastapi", exposure: "internal", min_instances: 0, max_instances: 3, image: "x/o:1" }, source_refs: [] },
    { id: "service:users", kind: "service", name: "users", props: { framework: "fastapi", exposure: "internal", min_instances: 0, max_instances: 3, image: "x/u:1" }, source_refs: [] },
    { id: "static_site:web", kind: "static_site", name: "web", props: { framework: "react" }, source_refs: [] },
  ],
  relations: [{ kind: "route", source: "api_gateway:public", target: "service:orders", props: { path: "/orders" } }],
};

test("add an API gateway: keys on, a quota per key", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "API gateway" }));
  await u.type(within(dialog).getByLabelText("Name", { exact: true }), "public");
  await u.clear(within(dialog).getByLabelText("Quota (requests/min per key)"));
  await u.type(within(dialog).getByLabelText("Quota (requests/min per key)"), "600");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));
  expect(edits).toEqual([{ op: "add_api_gateway", name: "public", keys: true, quota: 600 }]);
});

test("an API gateway card says keys and quota, and its product", async () => {
  graph = APIS;
  render(<App />);
  const card = (await screen.findByText("public", { selector: ".font-semibold" })).closest("[role=button]") as HTMLElement;
  expect(within(card).getByText("API gateway · keys · 600/min")).toBeInTheDocument();
  expect(within(card).getByText("API Gateway")).toBeInTheDocument();
});

test("an API gateway panel: keys off (and no quota), routes to services only", async () => {
  graph = APIS;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText("public", { selector: ".font-semibold" }));
  const panel = screen.getByRole("complementary", { name: "Edit public" });
  await u.selectOptions(within(panel).getByLabelText("API keys"), "off");
  await u.clear(within(panel).getByLabelText("Quota (requests/min per key)"));
  await u.type(within(panel).getByLabelText("Quota (requests/min per key)"), "0");
  await u.click(within(panel).getByRole("button", { name: "Save" }));
  const targets = [...(within(panel).getByLabelText("Route to") as HTMLSelectElement).options].map((o) => o.textContent);
  expect(targets).toEqual(["App…", "users"]); // services only, not the site
  await u.selectOptions(within(panel).getByLabelText("Route to"), "service:users");
  await u.type(within(panel).getByLabelText("Path"), "/users");
  await u.click(within(panel).getByRole("button", { name: "Route" }));
  expect(edits).toEqual([
    { op: "set_stack", node_id: "api_gateway:public", props: { keys: false, quota: 0 } },
    { op: "route", gateway: "public", target: "service:users", path: "/users" },
  ]);
});

// --- worker ---------------------------------------------------------------------

const WORKERS = {
  level: 1,
  nodes: [
    { id: "worker:mailer", kind: "worker", name: "mailer", props: { instances: 2, image: "x/m:1" }, source_refs: [{ path: "infra/mailer.tf", address: "google_cloud_run_v2_worker_pool.mailer" }] },
    { id: "queue:jobs", kind: "queue", name: "jobs", props: {}, source_refs: [] },
    { id: "service:api", kind: "service", name: "api", props: { framework: "fastapi", exposure: "internal", min_instances: 0, max_instances: 3, image: "x/a:1" }, source_refs: [] },
  ],
  relations: [{ kind: "link", source: "worker:mailer", target: "queue:jobs", props: { mode: "receive", env: ["JOBS_SUBSCRIPTION"] } }],
};

test("add a worker with its instances", async () => {
  render(<App />);
  const { u, dialog } = await openAddDialog();
  await u.click(within(dialog).getByRole("radio", { name: "Worker" }));
  await u.type(within(dialog).getByLabelText("Name"), "mailer");
  await u.clear(within(dialog).getByLabelText("Instances"));
  await u.type(within(dialog).getByLabelText("Instances"), "2");
  await u.click(within(dialog).getByRole("button", { name: "Create" }));
  expect(edits).toEqual([{ op: "add_worker", name: "mailer", instances: 2 }]);
});

test("a worker card: instances and product; it sits with the apps", async () => {
  graph = WORKERS;
  render(<App />);
  expect(await screen.findByText("Worker · 2 instances")).toBeInTheDocument();
  expect(screen.getByText("Cloud Run worker pool")).toBeInTheDocument();
});

test("a worker panel: instances editable, its queues, calls to services only", async () => {
  graph = WORKERS;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText("mailer"));
  const panel = screen.getByRole("complementary", { name: "Edit mailer" });
  expect(within(within(panel).getByRole("list", { name: "Queues" })).getByText("jobs")).toBeInTheDocument();
  expect(within(panel).queryByLabelText("Exposure")).not.toBeInTheDocument();
  await u.clear(within(panel).getByLabelText("Instances"));
  await u.type(within(panel).getByLabelText("Instances"), "3");
  await u.click(within(panel).getByRole("button", { name: "Save" }));
  await u.selectOptions(within(panel).getByLabelText("Call an app"), "api");
  await u.click(within(panel).getByRole("button", { name: "Call" }));
  expect(edits).toEqual([
    { op: "set_stack", node_id: "worker:mailer", props: { instances: 3 } },
    { op: "call", source: "worker:mailer", target: "service:api" },
  ]);
});

// --- job ------------------------------------------------------------------------

const JOBS = {
  level: 1,
  nodes: [
    { id: "job:report", kind: "job", name: "report", props: { schedule: "0 3 * * *", image: "x/r:1" }, source_refs: [{ path: "infra/report.tf", address: "google_cloud_run_v2_job.report" }] },
    { id: "job:cleanup", kind: "job", name: "cleanup", props: { schedule: "", image: "x/c:1" }, source_refs: [{ path: "infra/cleanup.tf", address: "aws_ecs_task_definition.cleanup" }] },
    { id: "database:main", kind: "database", name: "main", props: { engine: "postgres", size: "small" }, source_refs: [] },
    { id: "service:api", kind: "service", name: "api", props: { framework: "fastapi", exposure: "internal", min_instances: 0, max_instances: 3, image: "x/a:1" }, source_refs: [] },
  ],
  relations: [{ kind: "link", source: "job:report", target: "database:main", props: { access: "ro" } }],
};

test("add a job: on demand, on a preset schedule, or on a custom cron", async () => {
  render(<App />);
  for (const [runs, cron] of [["On demand", ""], ["Every day at 03:00 UTC", "0 3 * * *"], ["Custom cron", "*/15 * * * *"]]) {
    const { u, dialog } = await openAddDialog();
    await u.click(within(dialog).getByRole("radio", { name: "Job" }));
    await u.type(within(dialog).getByLabelText("Name"), "report");
    await u.selectOptions(within(dialog).getByLabelText("Runs"), runs);
    if (runs === "Custom cron") await u.type(within(dialog).getByLabelText("Cron (UTC)"), cron);
    await u.click(within(dialog).getByRole("button", { name: "Create" }));
  }
  expect(edits).toEqual([
    { op: "add_job", name: "report", schedule: "" },
    { op: "add_job", name: "report", schedule: "0 3 * * *" },
    { op: "add_job", name: "report", schedule: "*/15 * * * *" },
  ]);
});

test("a job card says when it runs, and the product", async () => {
  graph = JOBS;
  render(<App />);
  expect(await screen.findByText("Job · daily 03:00 UTC")).toBeInTheDocument();
  expect(screen.getByText("Job · on demand")).toBeInTheDocument();
  expect(screen.getByText("Cloud Run job")).toBeInTheDocument();
  expect(screen.getByText("ECS task")).toBeInTheDocument();
});

test("a job panel: change its schedule, link what it uses, call a service", async () => {
  graph = JOBS;
  render(<App />);
  const u = user();
  await u.click(await screen.findByText("report"));
  const panel = screen.getByRole("complementary", { name: "Edit report" });
  expect(within(panel).queryByLabelText("Exposure")).not.toBeInTheDocument();
  expect(within(panel).getByLabelText("Runs")).toHaveValue("0 3 * * *");
  await u.selectOptions(within(panel).getByLabelText("Runs"), "Custom cron");
  await u.clear(within(panel).getByLabelText("Cron (UTC)"));
  await u.type(within(panel).getByLabelText("Cron (UTC)"), "30 2 * * 1");
  await u.click(within(panel).getByRole("button", { name: "Save" }));
  await u.selectOptions(within(panel).getByLabelText("Call an app"), "api");
  await u.click(within(panel).getByRole("button", { name: "Call" }));
  expect(edits).toEqual([
    { op: "set_stack", node_id: "job:report", props: { schedule: "30 2 * * 1" } },
    { op: "call", source: "job:report", target: "service:api" },
  ]);
});
