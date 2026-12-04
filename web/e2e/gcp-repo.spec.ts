import { expect, test } from "@playwright/test";

test("a GCP repo shows every concept: files on top, apps -> data, third parties under, with tidy links", async ({ page }) => {
  await page.goto("http://127.0.0.1:4400/");
  for (const text of ["orders", "billing", "main", "analytics", "web", "stripe", "sendgrid", "sessions",
    "FastAPI · public", "Django · internal", "Postgres · medium", "MySQL · small", "Static site · React", "serves UI",
    "Redis · small"]) {
    await expect(page.getByText(text, { exact: true })).toBeVisible();
  }
  await expect(page.locator(".react-flow__edge")).toHaveCount(11);
  for (const label of ["BILLING_URL", "ORDERS_URL", "STRIPE_API_KEY", "SENDGRID_URL", "SESSIONS_URL"]) {
    await expect(page.locator(".edge-label").filter({ hasText: label })).toHaveCount(1);
  }
  await expect(page.getByText("Nothing here yet")).toHaveCount(0);

  // the middle reads left to right; files & messages above it, third parties under it
  const box = async (name: string) => (await page.getByText(name, { exact: true }).boundingBox())!;
  const zones = ["Files & messages", "Apps", "Data", "Third parties"];
  await expect(page.getByText("Users reach", { exact: true })).toHaveCount(0);
  // public apps say so on their card
  for (const name of ["orders", "web"]) await expect(page.locator(".react-flow__node-concept").filter({ hasText: name }).first().getByText("public", { exact: true })).toBeVisible();
  for (const z of zones) await expect(page.getByText(z, { exact: true })).toBeVisible();
  expect((await box("web")).x).toBeLessThan((await box("billing")).x);
  expect((await box("billing")).x).toBeLessThan((await box("main")).x);
  expect((await box("jobs")).y).toBeLessThan((await box("billing")).y);
  expect((await box("stripe")).y).toBeGreaterThan((await box("billing")).y);

  // no label sits on a card
  const cards = await page.locator(".react-flow__node-concept").evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()));
  const labels = await page.locator(".edge-label").evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()));
  for (const l of labels)
    for (const c of cards)
      expect(l.left < c.right && l.right > c.left && l.top < c.bottom && l.bottom > c.top).toBe(false);
});
