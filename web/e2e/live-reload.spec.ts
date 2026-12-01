import { expect, test } from "@playwright/test";
import { rmSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

const EXTRA = resolve("test-results/e2e-gcp/infra/extra.tf");

test.afterEach(() => rmSync(EXTRA, { force: true }));

test("saving a .tf file updates the canvas without a refresh", async ({ page }) => {
  await page.goto("http://127.0.0.1:4400/");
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
