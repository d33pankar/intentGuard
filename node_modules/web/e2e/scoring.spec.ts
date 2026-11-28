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

/** Rendered height of the tallest bar in a dashboard chart; 0 until it has data. */
async function tallestBar(page: Page, chart: string): Promise<number> {
  const bars = await page.getByTestId(chart).getByTestId("chart-bar").all();
  const boxes = await Promise.all(bars.map((bar) => bar.boundingBox()));
  return Math.max(0, ...boxes.map((box) => box?.height ?? 0));
}

test.describe("scoring journey", () => {
  test("upload a transcript, read the decision, find it in the list", async ({
    page,
  }) => {
    const stamp = Date.now().toString(36);
    // Distinct from the catalogue journey's numbers, which can run in the same millisecond.
    const digits = `8${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 900 + 100)}`;
    await login(page, "/products");
    await page.getByLabel(/^code/i).fill(`score-${stamp}`);
    await page.getByLabel(/^name/i).fill(`Scoring product ${stamp}`);
    await page.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);

    await page
      .getByRole("link", { name: "Score a communication" })
      .first()
      .click();
    await expect(page).toHaveURL(/\/communications\/new$/);
    // The dashboard's activity chart counts calls by date of call over a window
    // that ends on today's UTC date, so the call is dated today in UTC.
    const today = new Date().toISOString().slice(0, 10);
    const transcript = [
      `Customer Name: E2E ${stamp}`,
      `Date of Call: ${today}`,
      "---",
      "Agent: Hello, this is about our savings plan. Would you like to hear the details?",
      "Customer: Yes, I'm very interested! Please sign me up today and send me the details.",
    ].join("\n");
    await page.getByLabel(/transcript file/i).setInputFiles({
      name: "call.txt",
      mimeType: "text/plain",
      buffer: Buffer.from(transcript, "utf-8"),
    });
    await expect(page.getByTestId("extract-preview")).toContainText(
      `Customer name: E2E ${stamp}`,
    );
    await expect(page.getByLabel(/date of call/i)).toHaveValue(today);
    await page.getByLabel(/^product/i).selectOption(`score-${stamp}`);
    await page.getByLabel(/^phone/i).fill(digits);
    await page
      .getByRole("button", { name: /score the communication/i })
      .click();

    await expect(page).toHaveURL(/\/communications\/[0-9a-f-]{36}$/, {
      timeout: 20_000,
    });
    await expect(page.getByTestId("decision-pill")).toHaveText(
      /interested — continue/i,
      {
        timeout: 20_000,
      },
    );
    await expect(page.getByTestId("assessment-label")).toHaveText("INTERESTED");
    await expect(page.getByTestId("evidence")).toContainText(/sign me up/i);
    // The pair's first version, written by the engine, is in the history card.
    const history = page.getByTestId("decision-history");
    await expect(history).toContainText("v1");
    await expect(history).toContainText("Engine");
    await expect(page.getByTestId("communication-title")).toContainText(
      `E2E ${stamp}`,
    );

    await page.getByRole("link", { name: "Communications" }).first().click();
    await expect(page).toHaveURL(/\/communications$/);
    await expect(page.getByTestId("communications-table")).toContainText(
      `E2E ${stamp}`,
    );

    await page.getByRole("link", { name: "Dashboard" }).first().click();
    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(page.getByTestId("kpi-interested")).not.toHaveText("0");
    await expect(page.getByTestId("results-table")).toContainText(
      `E2E ${stamp}`,
    );
    // The call scored above is dated today, so it lands on the activity chart's
    // last day and in one score band: each chart must draw a visible bar (they
    // once all rendered 0 px tall).
    for (const chart of ["activity-chart", "score-histogram"]) {
      await expect
        .poll(() => tallestBar(page, chart), {
          message: `${chart} draws a bar taller than 0 px`,
        })
        .toBeGreaterThan(0);
    }
  });
});
