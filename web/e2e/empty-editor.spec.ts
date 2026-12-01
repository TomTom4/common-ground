import { expect, test } from "@playwright/test";

test("open on an empty repo shows the empty level 1 editor", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("e2e-repo")).toBeVisible();
  await expect(page.getByText("gcp · europe-west1")).toBeVisible();
  await expect(page.getByText("Nothing here yet")).toBeVisible();
  await expect(page.getByRole("button", { name: /add a service or a database/i })).toBeDisabled();
});

test("theme toggle switches between Studio and Graphite", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  const bg = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(await bg()).toBe("rgb(250, 250, 250)"); // Studio

  await page.getByRole("button", { name: /switch to dark theme/i }).click();
  expect(await bg()).toBe("rgb(22, 24, 29)"); // Graphite
});
