import { test } from "@playwright/test";

// Not an assertion: captures the real UI for review pages. Run with SHOTS=1.
test.skip(!process.env.SHOTS, "screenshots only on demand");

for (const scheme of ["light", "dark"] as const) {
  test(`screenshot gcp ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1100, height: 640 });
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("http://127.0.0.1:4400/");
    await page.getByText("orders", { exact: true }).waitFor();
    await page.screenshot({ path: `../.lavish/gcp-${scheme}.png` });
  });
}
