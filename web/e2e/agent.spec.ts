import { spawn, spawnSync } from "node:child_process";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import { EDIT_GCP_REPO, EDIT_GCP_URL, STATE_DIR } from "../playwright.config";

const env = { ...process.env, COMMON_GROUND_STATE_DIR: resolve(STATE_DIR) };
const cliArgs = (...args: string[]) => ["run", "--project", "..", "common-ground", ...args];

test("ask in the UI, the agent polls, replies, and the UI shows it", async ({ page }) => {
  await page.goto(EDIT_GCP_URL);
  await page.getByRole("button", { name: "Agent", exact: true }).click();
  const drawer = page.getByRole("complementary", { name: "Agent" });
  await expect(drawer.getByText("No agent listening")).toBeVisible();

  // the agent starts listening: the UI sees it
  const poll = spawn("uv", cliArgs("poll", EDIT_GCP_REPO, "--timeout", "20"), { env });
  let out = "";
  let err = "";
  poll.stdout.on("data", (d) => (out += d));
  poll.stderr.on("data", (d) => (err += d));
  const polled = new Promise<number>((done) => poll.on("close", done));
  await expect(drawer.getByText("Agent listening"), `poll said: ${out}${err}`).toBeVisible({ timeout: 15_000 });

  await page.locator(".react-flow__node").filter({ hasText: /^orders/ }).click();
  await drawer.getByLabel("Ask an agent").fill("add a redis cache for orders");
  await drawer.getByRole("button", { name: "Send" }).click();

  expect(await polled).toBe(0);
  expect(out).toContain("text: add a redis cache for orders");
  expect(out).toContain("about: service:orders");
  const id = /request: (\S+)/.exec(out)![1];
  await expect(drawer.getByText("working")).toBeVisible();

  const reply = spawnSync("uv", cliArgs("reply", id, "Added a Redis cache: infra/cache.tf", "--repo", EDIT_GCP_REPO), { env });
  expect(reply.status, String(reply.stderr)).toBe(0);
  await expect(drawer.getByText("Added a Redis cache: infra/cache.tf")).toBeVisible();
  await expect(drawer.getByText("answered")).toBeVisible();
});
