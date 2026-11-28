import { expect, type Page, test } from "@playwright/test";

const email = process.env.E2E_EMAIL ?? "e2e@intentguard.local";
const password = process.env.E2E_PASSWORD ?? "e2e-password-change-me";

async function login(page: Page, next: string) {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  await page.getByLabel(/email/i).fill(email);
  await page.getByLabel(/password/i).fill(password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(new RegExp(`${next.replace(/\//g, "\\/")}$`));
}

test.describe("catalogue and customers", () => {
  test("product → default campaign → new policy version → audit log", async ({
    page,
  }) => {
    const stamp = Date.now().toString(36);
    const code = `e2e-${stamp}`;
    await login(page, "/products");

    await page.getByLabel(/^code/i).fill(code);
    await page.getByLabel(/^name/i).fill(`E2E product ${stamp}`);
    await page.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);
    const productPath = new URL(page.url()).pathname;
    await expect(page.getByTestId("product-title")).toContainText(code);
    await expect(page.getByTestId("campaigns-table")).toContainText("Default");
    // The e2e user is an owner (audit.view): the product page shows its history.
    await expect(page.getByTestId("subject-history")).toContainText(
      "product.created",
    );

    await page.getByLabel(/campaign name/i).fill("Q4 push");
    await page.getByLabel(/window/i).selectOption("monthly");
    await page.getByRole("button", { name: /add campaign/i }).click();
    await expect(page.getByTestId("campaigns-table")).toContainText("Q4 push");

    await page.getByRole("link", { name: "Default" }).click();
    await expect(page).toHaveURL(/\/campaigns\/[0-9a-f-]{36}$/);
    await expect(page.getByTestId("policies-table")).toContainText("v1");
    await page.getByLabel(/^threshold/i).fill("0.55");
    await page.getByLabel(/review high/i).fill("0.7");
    // What a review costs (ADR-0033): stated by hand, no run named.
    await page.getByLabel("Cost of a review").fill("0.2");
    await page.getByLabel(/note/i).fill("e2e wider band");
    await page.getByRole("button", { name: /save as new version/i }).click();
    await expect(page.getByTestId("policies-table")).toContainText("v2");
    const saved = page
      .getByTestId("policies-table")
      .getByRole("row")
      .filter({ hasText: "e2e wider band" });
    await expect(saved).toHaveCount(1);
    await expect(saved).toContainText("/ 0.2");
    await expect(saved.getByTestId("policy-source-run")).toHaveText("By hand");

    // Settings → Audit log, narrowed to product creations: this run's product,
    // linked to its page. Other journeys write events at the same time.
    await page.getByRole("link", { name: "Members" }).first().click();
    await expect(page).toHaveURL(/\/settings\/members$/);
    await page.getByRole("link", { name: "Audit log" }).click();
    await expect(page).toHaveURL(/\/settings\/audit$/);
    await page.getByLabel(/^action/i).selectOption("product.created");
    const created = page
      .getByTestId("audit-table")
      .getByRole("row")
      .filter({ hasText: code });
    await expect(created).toHaveCount(1);
    await expect(created).toContainText("product.created");
    await expect(created.getByRole("link", { name: code })).toHaveAttribute(
      "href",
      productPath,
    );
  });

  test("customer is resolved, found by search and extended", async ({
    page,
  }) => {
    const digits = `9${Date.now().toString().slice(-9)}`;
    await login(page, "/customers");

    await page.getByLabel(/phone/i).fill(digits);
    await page.getByLabel(/full name/i).fill(`E2E ${digits}`);
    await page.getByRole("button", { name: /add customer/i }).click();
    await expect(page).toHaveURL(/\/customers\/MID-\d{6}$/);
    await expect(page.getByTestId("customer-title")).toContainText(
      `E2E ${digits}`,
    );
    await expect(page.getByTestId("identifiers-phone")).toContainText(digits);

    await page.getByLabel(/^kind/i).selectOption("email");
    await page.getByLabel(/^value/i).fill(`e2e-${digits}@example.com`);
    await page.getByRole("button", { name: /add identifier/i }).click();
    await expect(page.getByTestId("identifiers-email")).toContainText(
      `e2e-${digits}@example.com`,
    );

    await page.getByRole("link", { name: "Customers" }).first().click();
    await page.getByLabel(/search customers/i).fill(digits.slice(-6));
    await page.getByRole("button", { name: /^search$/i }).click();
    await expect(page.getByTestId("customers-table")).toContainText(
      `E2E ${digits}`,
    );

    // The same number with its country code resolves to the existing customer.
    await page
      .getByLabel(/phone/i)
      .fill(`+91 ${digits.slice(0, 5)} ${digits.slice(5)}`);
    await page.getByRole("button", { name: /add customer/i }).click();
    await expect(page.getByTestId("customer-notice")).toContainText(
      /matched existing/i,
    );
  });
});
