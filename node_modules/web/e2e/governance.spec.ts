import { expect, type Page, test } from "@playwright/test";

const email = process.env.E2E_EMAIL ?? "e2e@intentguard.local";
const password = process.env.E2E_PASSWORD ?? "e2e-password-change-me";

/** A number the customer reads out during the call: masked on receipt, never stored. */
const SPOKEN_PHONE = "+91 98765 43210";

async function login(page: Page, next: string) {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  await page.getByLabel(/email/i).fill(email);
  await page.getByLabel(/password/i).fill(password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(new RegExp(`${next.replace(/\//g, "\\/")}$`));
}

/**
 * Creates an organization of the owner's own on the page sign-up leads to
 * (POST /orgs); the API makes it this session's active organization. What the
 * journey changes stays in it: the shared "lab" organization never masks, and
 * every other journey's session still starts in the owner's first
 * organization, lab.
 */
async function createOrganization(page: Page, name: string, slug: string) {
  await login(page, "/orgs/new");
  await page.getByLabel("Organization name", { exact: true }).fill(name);
  await page.getByLabel("Slug", { exact: true }).fill(slug);
  await page.getByRole("button", { name: "Create organization" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
}

/**
 * Turns masking on in Settings → Organization through its confirmation
 * dialog. Reached through the sidebar, a client-side navigation, so the
 * switch is interactive by the time it is clicked.
 */
async function turnOnMasking(page: Page, slug: string) {
  await page
    .getByRole("link", { name: "Organization", exact: true })
    .first()
    .click();
  await expect(page).toHaveURL(/\/settings\/organization$/);
  // The organization the journey created, with the window new ones start with.
  await expect(page.getByText(`Slug: ${slug}.`)).toBeVisible();
  await expect(page.getByLabel("Retention (days)")).toHaveValue("90");

  const masking = page.getByRole("switch", {
    name: "Mask phones and emails in new text",
  });
  await expect(masking).not.toBeChecked();
  await masking.click();
  const dialog = page.getByTestId("masking-dialog");
  await expect(dialog).toContainText("Text already stored is not rewritten.");
  await dialog.getByRole("button", { name: "Turn on masking" }).click();
  await expect(dialog).toBeHidden();
  await expect(masking).toBeChecked();
}

async function createProduct(page: Page, code: string, name: string) {
  await page
    .getByRole("link", { name: "Products", exact: true })
    .first()
    .click();
  await expect(page).toHaveURL(/\/products$/);
  const form = page.getByTestId("product-form");
  await form.getByLabel(/^code/i).fill(code);
  await form.getByLabel(/^name/i).fill(name);
  await form.getByRole("button", { name: /create product/i }).click();
  await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);
}

interface Call {
  product: string;
  name: string;
  phone: string;
}

/**
 * Fills "Score a communication" with a call in which the customer reads out
 * `SPOKEN_PHONE`, and submits it. Every identity field is set, never left
 * over from a recently visited form.
 */
async function submitCall(page: Page, call: Call) {
  await page
    .getByRole("link", { name: "Score a communication" })
    .first()
    .click();
  await expect(page).toHaveURL(/\/communications\/new$/);
  const today = new Date().toISOString().slice(0, 10);
  const transcript = [
    `Customer Name: ${call.name}`,
    `Date of Call: ${today}`,
    "---",
    "Agent: Hello, this is about our savings plan. Shall I send you the details?",
    `Customer: Yes, please. Call me back on ${SPOKEN_PHONE} with the details.`,
  ].join("\n");
  const form = page.getByTestId("ingest-form");
  await form.getByLabel(/transcript file/i).setInputFiles({
    name: "call.txt",
    mimeType: "text/plain",
    buffer: Buffer.from(transcript, "utf-8"),
  });
  await expect(page.getByTestId("extract-preview")).toContainText(
    `Customer name: ${call.name}`,
  );
  await form.getByLabel(/^product/i).selectOption(call.product);
  await form.getByLabel(/^customer name/i).fill(call.name);
  await form.getByLabel(/^phone/i).fill(call.phone);
  await form.getByLabel(/^customer email/i).fill("");
  await form.getByRole("button", { name: /score the communication/i }).click();
}

test.describe("governance journey", () => {
  test("with masking turned on, a new transcript is stored with the phone it mentions masked", async ({
    page,
  }) => {
    // A new organization, its settings, a product and an upload that waits
    // for the worker: more than one page's time.
    test.slow();
    const stamp = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
    const slug = `e2e-gov-${stamp}`;
    const product = `gov-${stamp}`;
    const name = `E2E masked ${stamp}`;
    // The organization is this run's own, so no other journey's customer can
    // share the number; it is unique to the run all the same.
    const phone = `9${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 900 + 100)}`;

    await createOrganization(page, `E2E governance ${stamp}`, slug);
    await turnOnMasking(page, slug);
    await createProduct(page, product, `Governance product ${stamp}`);
    await submitCall(page, { product, name, phone });

    await expect(page).toHaveURL(/\/communications\/[0-9a-f-]{36}$/, {
      timeout: 20_000,
    });
    await expect(page.getByTestId("communication-title")).toContainText(name);
    const stored = page.getByTestId("transcript");
    await expect(stored).toContainText(
      "Call me back on [phone] with the details.",
    );
    await expect(stored).not.toContainText("98765");
    await expect(page.getByTestId("transcript-masked")).toHaveText(
      "Identifiers masked",
    );
  });
});
