import { readdirSync, readFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { EDIT_EMPTY_REPO, EDIT_EMPTY_URL, EDIT_GCP_REPO, EDIT_GCP_URL } from "../playwright.config";

// Each test builds on the previous one's files: run them in order.
test.describe.configure({ mode: "serial" });

/** All Terraform in the repo's infra folder, as one string. */
const terraform = (repo: string) => {
  const dir = join(repo, "infra");
  return existsSync(dir)
    ? readdirSync(dir).filter((f) => f.endsWith(".tf")).map((f) => readFileSync(join(dir, f), "utf8")).join("\n")
    : "";
};

const card = (page: Page, name: string) => page.locator(".react-flow__node").filter({ hasText: new RegExp(`^${name}`) });

/** Where a handle is once the canvas has stopped moving (it re-lays out and fits the view after a change). */
async function settledBox(page: Page, locator: ReturnType<Page["locator"]>) {
  let last = await locator.boundingBox();
  for (let i = 0; i < 30; i++) {
    await page.waitForTimeout(100);
    const now = await locator.boundingBox();
    if (now && last && now.x === last.x && now.y === last.y && now.width === last.width) return now;
    last = now;
  }
  return last;
}

async function dragLink(page: Page, service: string, database: string, handle = "") {
  const from = await settledBox(page, card(page, service).locator(".react-flow__handle.source"));
  const to = await settledBox(page, card(page, database).locator(`.react-flow__handle.target${handle && `[data-handleid="${handle}"]`}`));
  await page.mouse.move(from!.x + from!.width / 2, from!.y + from!.height / 2);
  await page.mouse.down();
  await page.mouse.move(to!.x + to!.width / 2, to!.y + to!.height / 2, { steps: 15 });
  await page.mouse.up();
}

test.describe("from an empty repo", () => {
  test("add a database: it shows on the canvas and lands in a .tf file", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await page.getByRole("button", { name: /add a service or a database/i }).click();
    const dialog = page.getByRole("dialog", { name: "New concept" });
    await dialog.getByText("Database", { exact: true }).click();
    await dialog.getByLabel("Name").fill("cache");
    await dialog.getByLabel("Size").selectOption("small");
    await dialog.getByRole("button", { name: "Create" }).click();

    await expect(dialog).toHaveCount(0);
    await expect(page.getByText("Postgres · small")).toBeVisible();
    expect(terraform(EDIT_EMPTY_REPO)).toContain('resource "google_sql_database_instance" "cache"');
    expect(existsSync(join(EDIT_EMPTY_REPO, "infra", "providers.tf"))).toBe(true);
  });

  test("add a MongoDB database: an Atlas cluster in Terraform", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "New concept" });
    await dialog.getByText("Database", { exact: true }).click();
    await dialog.getByLabel("Name").fill("events");
    await dialog.getByLabel("Engine").selectOption("mongodb");
    await dialog.getByRole("button", { name: "Create" }).click();

    await expect(card(page, "events")).toContainText("MongoDB · small");
    await expect(card(page, "events")).toContainText("Atlas");
    expect(terraform(EDIT_EMPTY_REPO)).toContain('resource "mongodbatlas_advanced_cluster" "events"');
  });

  test("add a service: Cloud Run in Terraform, FastAPI skeleton in services/", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "New concept" });
    await dialog.getByLabel("Name").fill("api");
    await dialog.getByLabel("Exposure").selectOption("public");
    await dialog.getByRole("button", { name: "Create" }).click();

    await expect(page.getByText("FastAPI · public")).toBeVisible();
    expect(terraform(EDIT_EMPTY_REPO)).toContain('resource "google_cloud_run_v2_service" "api"');
    expect(existsSync(join(EDIT_EMPTY_REPO, "services", "api", "pyproject.toml"))).toBe(true);
  });

  test("drag from a service to a database links them", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await expect(card(page, "api")).toBeVisible();
    await dragLink(page, "api", "cache");

    await expect(page.locator(".react-flow__edge")).toHaveCount(1);
    await expect(page.locator(".edge-label")).toHaveText("CACHE_DB_* · rw");
    expect(terraform(EDIT_EMPTY_REPO)).toContain("CACHE_DB_ACCESS");
  });

  test("add a static site, then drag from it to a service: it calls the service", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "New concept" });
    await dialog.getByText("Static site", { exact: true }).click();
    await dialog.getByLabel("Name").fill("web");
    await dialog.getByLabel("Framework").selectOption("react");
    await dialog.getByRole("button", { name: "Create" }).click();
    await expect(page.getByText("Static site · React")).toBeVisible();

    await dragLink(page, "web", "api");
    await expect(page.locator(".edge-label").filter({ hasText: "API_URL" })).toHaveCount(1);
    expect(terraform(EDIT_EMPTY_REPO)).toMatch(/API_URL\s*=\s*google_cloud_run_v2_service\.api\.uri/);
    expect(existsSync(join(EDIT_EMPTY_REPO, "sites", "web", "package.json"))).toBe(true);
  });

  test("add a cache, then drag from a service to it: Redis URL on the service", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "New concept" });
    await dialog.getByText("Cache", { exact: true }).click();
    await dialog.getByLabel("Name").fill("sessions");
    await dialog.getByRole("button", { name: "Create" }).click();
    await expect(card(page, "sessions")).toContainText("Redis · small");

    await dragLink(page, "api", "sessions");
    await expect(page.locator(".edge-label").filter({ hasText: "SESSIONS_URL" })).toHaveCount(1);
    const tf = terraform(EDIT_EMPTY_REPO);
    expect(tf).toContain('resource "google_redis_instance" "sessions"');
    expect(tf).toContain("SESSIONS_URL");
    expect(tf).toContain("vpc_access {");
  });
  test("add a queue, then drag from a service to it: the service sends to Pub/Sub", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "New concept" });
    await dialog.getByText("Queue", { exact: true }).click();
    await dialog.getByLabel("Name").fill("jobs");
    await dialog.getByRole("button", { name: "Create" }).click();
    await expect(card(page, "jobs")).toContainText("Pub/Sub");

    await dragLink(page, "api", "jobs");
    await expect(page.locator(".edge-label").filter({ hasText: "JOBS_TOPIC · send" })).toHaveCount(1);
    const tf = terraform(EDIT_EMPTY_REPO);
    expect(tf).toContain('resource "google_pubsub_topic" "jobs"');
    expect(tf).toContain("roles/pubsub.publisher");
  });

  test("add a worker, then drag it to the queue: it receives, with no URL", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "New concept" });
    await dialog.getByText("Worker", { exact: true }).click();
    await dialog.getByLabel("Name").fill("mailer");
    await dialog.getByRole("button", { name: "Create" }).click();
    await expect(card(page, "mailer")).toContainText("Cloud Run worker pool");
    await expect(card(page, "mailer").locator(".react-flow__handle.target")).toHaveCount(0);

    await dragLink(page, "mailer", "jobs");
    await expect(page.locator(".edge-label").filter({ hasText: "JOBS_SUBSCRIPTION · receive" })).toHaveCount(1);
    const tf = terraform(EDIT_EMPTY_REPO);
    expect(tf).toContain('resource "google_cloud_run_v2_worker_pool" "mailer"');
    expect(tf).toContain("roles/pubsub.subscriber");
  });

  test("add a job that runs every day, then drag it to the database: no URL, a schedule", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "New concept" });
    await dialog.getByText("Job", { exact: true }).click();
    await dialog.getByLabel("Name").fill("report");
    await dialog.getByLabel("Runs").selectOption({ label: "Every day at 03:00 UTC" });
    await dialog.getByRole("button", { name: "Create" }).click();
    await expect(card(page, "report")).toContainText("Job · daily 03:00 UTC");
    await expect(card(page, "report")).toContainText("Cloud Run job");
    await expect(card(page, "report").locator(".react-flow__handle.target")).toHaveCount(0);

    await dragLink(page, "report", "cache");
    await expect(page.locator(".edge-label").filter({ hasText: "CACHE_DB_* · rw" })).toHaveCount(2);
    const tf = terraform(EDIT_EMPTY_REPO);
    expect(tf).toContain('resource "google_cloud_run_v2_job" "report"');
    expect(tf).toContain('resource "google_cloud_scheduler_job" "report"');
    expect(tf).toContain('schedule = "0 3 * * *"');
  });

  test("add a topic: drop on its left to publish, on its right to subscribe; the API does both", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "New concept" });
    await dialog.getByText("Topic", { exact: true }).click();
    await dialog.getByLabel("Name").fill("orders");
    await dialog.getByRole("button", { name: "Create" }).click();
    await expect(card(page, "orders")).toContainText("Topic · fan-out");

    await dragLink(page, "api", "orders", "publish");
    await expect(page.locator(".edge-label").filter({ hasText: "ORDERS_TOPIC · publish" })).toHaveCount(1);
    await dragLink(page, "mailer", "orders", "subscribe");
    await expect(page.locator(".edge-label").filter({ hasText: "ORDERS_SUBSCRIPTION · subscribe" })).toHaveCount(1);
    await dragLink(page, "api", "orders", "subscribe");
    await expect(page.locator(".edge-label").filter({ hasText: "ORDERS_SUBSCRIPTION · subscribe" })).toHaveCount(2);
    await expect(page.locator(".edge-label").filter({ hasText: "ORDERS_TOPIC · publish" })).toHaveCount(1);
    const tf = terraform(EDIT_EMPTY_REPO);
    expect(tf).toContain('resource "google_pubsub_topic" "orders"');
    expect(tf).toContain('resource "google_pubsub_subscription" "orders_mailer"');
    expect(tf).toContain('resource "google_pubsub_subscription" "orders_api"');
    expect(tf).toContain('resource "google_pubsub_topic_iam_member" "api_orders"');
  });

  test("add a gateway and a domain: drag the gateway to the site and the API, the domain to the gateway", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    const add = async (kind: string, name: string, fill?: (d: ReturnType<typeof page.getByRole>) => Promise<void>) => {
      await page.getByRole("button", { name: "Add", exact: true }).click();
      const dialog = page.getByRole("dialog", { name: "New concept" });
      await dialog.getByText(kind, { exact: true }).click();
      await dialog.getByLabel("Name", { exact: true }).fill(name);
      if (fill) await fill(dialog);
      await dialog.getByRole("button", { name: "Create" }).click();
    };
    await add("Gateway", "front", (d) => d.getByLabel("CDN").selectOption("on"));
    await expect(card(page, "front")).toContainText("Gateway · CDN on");
    await add("Domain", "shop", (d) => d.getByLabel("DNS name").fill("example.com"));
    await expect(card(page, "shop")).toContainText("Cloud DNS");

    await dragLink(page, "front", "web");
    await expect(page.locator(".edge-label").filter({ hasText: /^\/$/ })).toHaveCount(1);
    await dragLink(page, "front", "api");
    await expect(page.locator(".edge-label").filter({ hasText: "/api" })).toHaveCount(1);
    await dragLink(page, "shop", "front");
    await expect(page.locator(".edge-label").filter({ hasText: "example.com" })).toHaveCount(1);
    const tf = terraform(EDIT_EMPTY_REPO);
    expect(tf).toContain('resource "google_compute_url_map" "front"');
    expect(tf).toContain('domains = ["example.com"]');
    expect(tf).toContain("enable_cdn");
  });

  test("add an API gateway with a quota, then drag it to the API: keys, quota, and only the gateway may call it", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "New concept" });
    await dialog.getByText("API gateway", { exact: true }).click();
    await dialog.getByLabel("Name", { exact: true }).fill("public");
    await dialog.getByLabel("Quota (requests/min per key)").fill("600");
    await dialog.getByRole("button", { name: "Create" }).click();
    await expect(card(page, "public")).toContainText("API gateway · keys · 600/min");

    await dragLink(page, "public", "api");
    await expect(page.locator(".edge-label").filter({ hasText: /^\/api$/ })).toHaveCount(2); // the gateway's route, and this one
    const tf = terraform(EDIT_EMPTY_REPO);
    expect(tf).toContain('resource "google_api_gateway_gateway" "public"');
    expect(tf).toContain('"/api" = google_cloud_run_v2_service.api.uri');
    expect(tf).toContain('provider "google-beta"');
  });

  test("add a bucket, then drag from a service to it: bucket name and IAM grant", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await page.getByRole("button", { name: "Add", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "New concept" });
    await dialog.getByText("Bucket", { exact: true }).click();
    await dialog.getByLabel("Name").fill("uploads");
    await dialog.getByRole("button", { name: "Create" }).click();
    await expect(card(page, "uploads")).toContainText("Bucket · private");

    await dragLink(page, "api", "uploads");
    await expect(page.locator(".edge-label").filter({ hasText: "UPLOADS_BUCKET · rw" })).toHaveCount(1);
    const tf = terraform(EDIT_EMPTY_REPO);
    expect(tf).toContain('resource "google_storage_bucket" "uploads"');
    expect(tf).toContain('resource "google_storage_bucket_iam_member" "api_uploads"');
    expect(tf).toContain("roles/storage.objectUser");
  });


  test("use a third party from the service panel: env var from a vault secret", async ({ page }) => {
    await page.goto(EDIT_EMPTY_URL);
    await card(page, "api").click();
    const panel = page.getByRole("complementary", { name: "Edit api" });
    await panel.getByLabel("Third party").fill("stripe");
    await panel.getByRole("button", { name: "Use" }).click();

    await expect(card(page, "stripe")).toContainText("Third party · not managed");
    await expect(page.locator(".edge-label").filter({ hasText: "STRIPE_API_KEY" })).toHaveCount(1);
    expect(terraform(EDIT_EMPTY_REPO)).toContain('resource "google_secret_manager_secret" "stripe_api_key"');
  });
});

test.describe("on an existing GCP repo", () => {
  test("change a service's exposure from its panel", async ({ page }) => {
    await page.goto(EDIT_GCP_URL);
    await card(page, "orders").click();
    const panel = page.getByRole("complementary", { name: "Edit orders" });
    await panel.getByLabel("Exposure").selectOption("internal");
    await panel.getByRole("button", { name: "Save" }).click();

    await expect(card(page, "orders")).toContainText("FastAPI · internal");
    expect(readFileSync(join(EDIT_GCP_REPO, "infra", "services.tf"), "utf8")).toMatch(/INGRESS_TRAFFIC_INTERNAL_ONLY/);
  });

  test("set the image CI pushes, from the panel", async ({ page }) => {
    await page.goto(EDIT_GCP_URL);
    await card(page, "billing").click();
    const panel = page.getByRole("complementary", { name: "Edit billing" });
    await panel.getByLabel("Image").fill("europe-docker.pkg.dev/acme/billing:2.0.0");
    await panel.getByRole("button", { name: "Save" }).click();

    await expect.poll(() => readFileSync(join(EDIT_GCP_REPO, "infra", "services.tf"), "utf8")).toContain(
      'image = "europe-docker.pkg.dev/acme/billing:2.0.0"');
    await expect(panel.getByRole("button", { name: "Save" })).toBeDisabled(); // re-read: nothing left to save
  });

  test("switch a link to read-only", async ({ page }) => {
    await page.goto(EDIT_GCP_URL);
    await card(page, "orders").click();
    await page.getByLabel("Access to main").selectOption("ro");

    await expect(page.locator(".edge-label").filter({ hasText: "MAIN_DB_* · ro" })).toHaveCount(1);
    expect(terraform(EDIT_GCP_REPO)).toMatch(/MAIN_DB_ACCESS[\s\S]*"ro"/);
  });

  test("a refused edit shows its code and changes nothing", async ({ page }) => {
    await page.goto(EDIT_GCP_URL);
    const before = terraform(EDIT_GCP_REPO);
    await card(page, "main").click();
    const panel = page.getByRole("complementary", { name: "Edit main" });
    await panel.getByRole("button", { name: "Remove main" }).click();

    await expect(panel.getByText("IN_USE")).toBeVisible();
    expect(terraform(EDIT_GCP_REPO)).toBe(before);
  });

  test("remove a database nobody uses", async ({ page }) => {
    await page.goto(EDIT_GCP_URL);
    await card(page, "analytics").click();
    await page.getByRole("button", { name: "Remove analytics" }).click();

    await expect(card(page, "analytics")).toHaveCount(0);
    await expect(page.getByRole("complementary")).toHaveCount(0);
    expect(terraform(EDIT_GCP_REPO)).not.toContain('"analytics"');
  });
});
