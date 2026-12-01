import { test } from "@playwright/test";

// Not an assertion: captures the real UI for review pages. Run with SHOTS=1.
test.skip(!process.env.SHOTS, "screenshots only on demand");

for (const scheme of ["light", "dark"] as const) {
  test(`screenshot ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 1100, height: 640 });
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/");
    await page.getByText("Nothing here yet").waitFor();
    await page.screenshot({ path: `../.lavish/skeleton-${scheme}.png` });
  });
}
