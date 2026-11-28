import { expect, test } from "@playwright/test";

const email = process.env.E2E_EMAIL ?? "e2e@intentguard.local";
const password = process.env.E2E_PASSWORD ?? "e2e-password-change-me";

test.describe("authenticated journey", () => {
  test("login, settings, api key, logout", async ({ page }) => {
    await page.goto("/login?next=%2Fsettings%2Fmembers");
    await page.getByLabel(/email/i).fill(email);
    await page.getByLabel(/password/i).fill(password);
    await page.getByRole("button", { name: /sign in/i }).click();
    await expect(page).toHaveURL(/\/settings\/members$/);
    await expect(page.getByTestId("user-email")).toHaveText(email);
    await expect(page.getByTestId("members-list")).toContainText(email);

    // Signed in already: the sign-in page sends the visitor on, no form.
    await page.goto("/login?next=%2Fsettings%2Fmembers");
    await expect(page).toHaveURL(/\/settings\/members$/);
    await expect(page.getByRole("button", { name: /sign in/i })).toHaveCount(0);

    await page.getByRole("link", { name: "API keys" }).first().click();
    await expect(page).toHaveURL(/\/settings\/api-keys$/);
    await page.getByLabel(/name/i).fill("e2e key");
    await page.getByRole("button", { name: /create key/i }).click();
    await expect(page.getByTestId("api-key-secret")).toContainText(/^ig_/);
    await expect(page.getByTestId("api-keys-list")).toContainText("e2e key");

    await page.getByRole("button", { name: /sign out/i }).click();
    await expect(page).toHaveURL(/\/login/);
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/login\?next=%2Fdashboard/);
  });

  test("an expired session signs in back to the requested page", async ({
    page,
    context,
    baseURL,
  }) => {
    // A session cookie the API no longer knows: the proxy lets the request
    // through (it only checks that a cookie exists), and the page's session
    // check sends the browser to sign-in with the requested page as next.
    await context.addCookies([
      { name: "ig_session", value: "expired-session", url: baseURL },
    ]);
    await page.goto("/settings/members");
    await expect(page).toHaveURL(/\/login\?next=%2Fsettings%2Fmembers$/);

    await page.getByLabel(/email/i).fill(email);
    await page.getByLabel(/password/i).fill(password);
    await page.getByRole("button", { name: /sign in/i }).click();
    await expect(page).toHaveURL(/\/settings\/members$/);
    await expect(page.getByTestId("members-list")).toContainText(email);
  });

  test("wrong password shows an error", async ({ page }) => {
    // A login no account has, new on every attempt. allauth answers it as it
    // answers a wrong password for a real account, and counts the failure
    // twice: for the address (ten a minute) and for the login (five in five
    // minutes). Every journey signs in as the owner from the runner's one
    // address, so failing as the owner here would, after a few reruns or
    // retries, lock every other journey out. This is the journeys' only
    // failed sign-in, so neither limit can trip: "too many" is not an answer
    // this test accepts.
    const nobody = `nobody-${Date.now().toString(36)}-${Math.floor(Math.random() * 1e6)}@intentguard.local`;
    await page.goto("/login");
    await page.getByLabel(/email/i).fill(nobody);
    await page.getByLabel(/password/i).fill("definitely-not-the-password");
    await page.getByRole("button", { name: /sign in/i }).click();
    await expect(
      page.getByText(/not correct|incorrect/i).first(),
    ).toBeVisible();
    await expect(page).toHaveURL(/\/login/);
  });
});
