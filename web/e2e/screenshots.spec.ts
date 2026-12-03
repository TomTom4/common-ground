import { test, type Page } from "@playwright/test";

/** Wait until edge labels are drawn and CSS transitions are over. */
async function settle(page: Page) {
  if (await page.locator(".react-flow__edge").count()) await page.locator(".edge-label").first().waitFor();
  await page.waitForTimeout(400);
}

// Not an assertion: captures the real UI for review pages. Run with SHOTS=1.
test.skip(!process.env.SHOTS, "screenshots only on demand");

for (const scheme of ["light", "dark"] as const) {
  test(`screenshot gcp ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1400, height: 900 });
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("http://127.0.0.1:4400/");
    await page.getByText("orders", { exact: true }).waitFor();
    await settle(page);
    await page.screenshot({ path: `../.lavish/gcp-${scheme}.png` });
  });
}

for (const scheme of ["light", "dark"] as const) {
  test(`screenshot panel ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1400, height: 900 });
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("http://127.0.0.1:4400/");
    await page.getByText("orders", { exact: true }).click();
    await page.getByRole("complementary").waitFor();
    await settle(page);
    await page.screenshot({ path: `../.lavish/panel-${scheme}.png` });
  });

  test(`screenshot add dialog ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1400, height: 900 });
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/");
    await page.getByRole("button", { name: /add a service or a database/i }).click();
    await page.getByRole("dialog").waitFor();
    await settle(page);
    await page.screenshot({ path: `../.lavish/add-${scheme}.png` });
  });
}

test("screenshot agent drawer", async ({ page, request }) => {
  await page.setViewportSize({ width: 1400, height: 900 });
  await page.emulateMedia({ colorScheme: "light" });
  const url = "http://127.0.0.1:4400";
  const { id } = await (await request.post(url + "/api/requests", { data: { text: "add a Redis cache in front of orders", node_id: "service:orders" } })).json();
  await request.get(url + "/api/requests/next?timeout=1");
  await request.post(`${url}/api/requests/${id}/reply`, { data: { text: "Added infra/cache.tf (Memorystore, small) and CACHE_URL on orders." } });
  await page.goto(url);
  await page.getByRole("button", { name: "Agent", exact: true }).click();
  await settle(page);
  await page.screenshot({ path: "../.lavish/agent-light.png" });
});
