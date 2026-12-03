import { expect, test } from "@playwright/test";

test("a GCP repo shows every concept, left to right, with tidy links", async ({ page }) => {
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

  // zones read left to right
  const x = async (name: string) => (await page.getByText(name, { exact: true }).boundingBox())!.x;
  const zones = ["Users reach", "Apps", "Data", "Third parties"];
  for (const z of zones) await expect(page.getByText(z, { exact: true })).toBeVisible();
  expect(await x("web")).toBeLessThan(await x("billing"));
  expect(await x("billing")).toBeLessThan(await x("stripe"));

  // no label sits on a card
  const cards = await page.locator(".react-flow__node-concept").evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()));
  const labels = await page.locator(".edge-label").evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()));
  for (const l of labels)
    for (const c of cards)
      expect(l.left < c.right && l.right > c.left && l.top < c.bottom && l.bottom > c.top).toBe(false);
});
