import { expect, test } from "@playwright/test";

test("login page renders and reports API status", async ({ page }) => {
  await page.goto("/login");
  await expect(page.getByRole("heading", { name: /sign in/i })).toBeVisible();
  await expect(page.getByTestId("api-status")).toHaveText(/connected/);
});

test("protected routes redirect to login without a session", async ({
  page,
}) => {
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login\?next=%2Fdashboard/);
});
