import { expect, test } from "@playwright/test";

test("a GCP repo shows its services, databases and links", async ({ page }) => {
  await page.goto("http://127.0.0.1:4400/");
  for (const text of ["orders", "billing", "main", "analytics", "FastAPI · public", "Django · internal", "Postgres · medium", "MySQL · small"]) {
    await expect(page.getByText(text, { exact: true })).toBeVisible();
  }
  await expect(page.locator(".react-flow__edge")).toHaveCount(6);
  await expect(page.getByText("Nothing here yet")).toHaveCount(0);
});
