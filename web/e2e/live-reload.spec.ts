import { expect, test } from "@playwright/test";
import { rmSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { LIVE_REPO, LIVE_URL } from "../playwright.config";

const EXTRA = resolve(LIVE_REPO, "infra/extra.tf");

test.afterEach(() => rmSync(EXTRA, { force: true }));

test("saving a .tf file updates the canvas without a refresh", async ({ page }) => {
  await page.goto(LIVE_URL);
  await expect(page.getByText("orders", { exact: true })).toBeVisible();
  await expect(page.getByText("extra", { exact: true })).toHaveCount(0);

  writeFileSync(
    EXTRA,
    'resource "google_sql_database_instance" "extra" {\n  database_version = "POSTGRES_16"\n  settings {\n    tier = "db-custom-8-30720"\n  }\n}\n',
  );
  await expect(page.getByText("extra", { exact: true })).toBeVisible({ timeout: 5000 });
  await expect(page.getByText("Postgres · large")).toBeVisible();

  rmSync(EXTRA);
  await expect(page.getByText("extra", { exact: true })).toHaveCount(0, { timeout: 5000 });
});
