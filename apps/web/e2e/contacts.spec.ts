import { expect, type Page, test } from "@playwright/test";

const email = process.env.E2E_EMAIL ?? "e2e@intentguard.local";
const password = process.env.E2E_PASSWORD ?? "e2e-password-change-me";

const MINUTE = 60_000;

/** Import format v1's header: the columns in the importer's order. */
const HEADER =
  "event_id,occurred_at,channel,outcome,mid,phone,email,full_name,product_code,campaign_id,duration_seconds,agent_ref";

/** An attempt to import: its event id, when it happened and what came of it. */
interface Attempt {
  eventId: string;
  occurredAt: string;
  outcome: string;
}

/** Whom a file's attempts reached for: a phone, the name it gives, a product. */
interface Target {
  phone: string;
  name: string;
  code: string;
}

async function login(page: Page, next: string) {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  await page.getByLabel(/email/i).fill(email);
  await page.getByLabel(/password/i).fill(password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(new RegExp(`${next.replace(/\//g, "\\/")}$`));
}

/** An instant in RFC 3339 with an explicit UTC offset, as the importer requires. */
function rfc3339(ms: number): string {
  return new Date(ms).toISOString().replace(/\.\d{3}Z$/, "+00:00");
}

/** A moment as the page shows it: `formatDate`, in the browser's locale and timezone. */
function shownInBrowser(page: Page, iso: string): Promise<string> {
  return page.evaluate((value) => new Date(value).toLocaleString(), iso);
}

/**
 * A CSV file of calls to the target in its product's default campaign, one
 * row per attempt. The phone is new: the first row creates the customer, who
 * takes the name.
 */
function attemptsFile(fileName: string, attempts: Attempt[], target: Target) {
  const csv = [
    HEADER,
    ...attempts.map((a) =>
      [
        a.eventId,
        a.occurredAt,
        "call",
        a.outcome,
        "",
        target.phone,
        "",
        target.name,
        target.code,
        "",
        a.outcome === "connected" ? "185" : "",
        "e2e",
      ].join(","),
    ),
  ].join("\n");
  return {
    name: fileName,
    mimeType: "text/csv",
    buffer: Buffer.from(csv, "utf-8"),
  };
}

/**
 * The import page, reached through the sidebar and the Import button,
 * client-side navigations: a full load followed at once by the upload can
 * hand the file to the input before the form has hydrated, and the change
 * is lost.
 */
async function openImport(page: Page) {
  await page.getByRole("link", { name: "Contacts" }).first().click();
  await expect(page).toHaveURL(/\/contacts$/);
  await page.getByRole("link", { name: "Import attempts" }).click();
  await expect(page).toHaveURL(/\/contacts\/import$/);
}

/**
 * The customer status page, narrowed to one status. Next keeps a page it
 * left recently and shows it again as it was, filters included, so the
 * status is chosen on every visit; the pages it keeps stay in the document,
 * hidden, which a role query passes over.
 */
async function openStatus(page: Page, status: string) {
  await page.getByRole("link", { name: "Customer status" }).first().click();
  await expect(page).toHaveURL(/\/status$/);
  await page
    .getByRole("combobox", { name: "Status", exact: true })
    .selectOption(status);
}

test.describe("contacts journey", () => {
  test("import attempts, import them again, read the customer's contact history, follow a tried customer to a decision", async ({
    page,
  }) => {
    // Scoring a call waits for the worker.
    test.slow();
    const stamp = Date.now().toString(36);
    // 5…: distinct from the other journeys' numbers (6… to 9…), which can run in the same millisecond.
    const digits = `5${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 900 + 100)}`;
    const phone = `+91 ${digits.slice(0, 5)} ${digits.slice(5)}`;
    const code = `contacts-${stamp}`;
    const productName = `Contacts product ${stamp}`;
    const name = `E2E contacts ${stamp}`;

    // A product whose default campaign takes the attempts.
    await login(page, "/products");
    await page.getByLabel(/^code/i).fill(code);
    await page.getByLabel(/^name/i).fill(productName);
    await page.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);

    // Four tries ten minutes apart within the last hour (a time in the future
    // is refused); the third reached the customer. The demo seed dates every
    // attempt an hour or more before now, so these lead the newest-first
    // contacts list.
    const start = Math.floor((Date.now() - 50 * MINUTE) / MINUTE) * MINUTE;
    const attempts = ["no_answer", "declined", "connected", "busy"].map(
      (outcome, i) => ({
        eventId: `e2e-${stamp}-${i + 1}`,
        occurredAt: rfc3339(start + i * 10 * MINUTE),
        outcome,
      }),
    );
    const connected = attempts[2];
    const file = attemptsFile(`attempts-${stamp}.csv`, attempts, {
      phone,
      name,
      code,
    });

    await openImport(page);
    const report = page.getByTestId("import-report");
    await page.getByLabel(/attempts file/i).setInputFiles(file);
    await page.getByRole("button", { name: "Import attempts" }).click();
    await expect(report.getByTestId("import-count-total")).toHaveText("4");
    await expect(report.getByTestId("import-count-created")).toHaveText("4");
    await expect(report.getByTestId("import-count-rejected")).toHaveText("0");

    // The same file again: every event id is known, so nothing changes.
    await page.getByLabel(/attempts file/i).setInputFiles(file);
    await page.getByRole("button", { name: "Import attempts" }).click();
    await expect(report.getByTestId("import-count-duplicates")).toHaveText("4");
    await expect(report.getByTestId("import-count-created")).toHaveText("0");

    // The contacts page lists the four attempts under the customer; its MID
    // opens the customer.
    await page.getByRole("link", { name: "Contacts" }).first().click();
    await expect(page).toHaveURL(/\/contacts$/);
    const rows = page
      .getByTestId("contacts-table")
      .getByRole("row")
      .filter({ hasText: name });
    await expect(rows).toHaveCount(4);
    const customer = rows.first().getByRole("link", { name: /^MID-\d+$/ });
    const mid = (await customer.textContent()) ?? "";
    expect(mid).toMatch(/^MID-\d+$/);
    await customer.click();
    await expect(page).toHaveURL(new RegExp(`/customers/${mid}$`));

    // One campaign, four attempts: last contacted at the connected one, the
    // other three failed, the last attempt busy.
    const campaign = page
      .getByTestId("contact-summary")
      .getByRole("row")
      .filter({ hasText: `${productName} · Default` });
    // A fresh page under parallel journeys: its summary can take a few seconds.
    await expect(campaign).toHaveCount(1, { timeout: 15_000 });
    await expect(campaign.getByTestId("attempts-total")).toHaveText("4");
    await expect(campaign.getByTestId("attempts-breakdown")).toHaveText(
      "1 successful · 3 failed",
    );
    const lastContacted = campaign.getByTestId("last-contacted");
    await expect(lastContacted).toHaveText(
      await shownInBrowser(page, connected.occurredAt),
    );
    expect(
      Date.parse((await lastContacted.getAttribute("datetime")) ?? ""),
    ).toBe(Date.parse(connected.occurredAt));
    await expect(campaign.getByTestId("last-attempt")).toContainText("Busy");

    // Another new customer, tried twice for the same product and never
    // reached, with no call: Not contacted in its campaign (ADR-0021).
    // 4…: no journey's numbers start with 4, this one's first customer
    // included.
    const triedDigits = `4${digits.slice(1)}`;
    const tried: Target = {
      phone: `+91 ${triedDigits.slice(0, 5)} ${triedDigits.slice(5)}`,
      name: `E2E not contacted ${stamp}`,
      code,
    };
    const triedStart = Math.floor((Date.now() - 30 * MINUTE) / MINUTE) * MINUTE;
    const tries = ["no_answer", "busy"].map((outcome, i) => ({
      eventId: `e2e-${stamp}-tried-${i + 1}`,
      occurredAt: rfc3339(triedStart + i * 10 * MINUTE),
      outcome,
    }));

    await openImport(page);
    await page
      .getByLabel(/attempts file/i)
      .setInputFiles(attemptsFile(`tries-${stamp}.csv`, tries, tried));
    await page.getByRole("button", { name: "Import attempts" }).click();
    await expect(report.getByTestId("import-count-total")).toHaveText("2");
    await expect(report.getByTestId("import-count-created")).toHaveText("2");

    // The status page lists the pair among those not contacted: no attempt
    // connected, and no decision to link to.
    await openStatus(page, "not_contacted");
    const triedRow = page
      .getByTestId("status-table")
      .getByRole("row")
      .filter({ hasText: tried.name });
    await expect(triedRow).toHaveCount(1);
    await expect(triedRow.getByTestId("status-pill")).toHaveText(
      "Not contacted",
    );
    await expect(triedRow.getByTestId("status-pill")).toHaveAttribute(
      "data-status",
      "not_contacted",
    );
    await expect(triedRow).toContainText(`${productName} · Default`);
    await expect(triedRow).toContainText("0 / 2");
    await expect(triedRow.getByTestId("status-decision-link")).toHaveCount(0);
    // The filter keeps out the first customer, reached once: Contacted.
    const reachedRow = page
      .getByTestId("status-table")
      .getByRole("row")
      .filter({ hasText: name });
    await expect(reachedRow).toHaveCount(0);

    // A call from that customer about the same product, clearly interested:
    // the engine decides the pair, and its status follows the decision.
    await page
      .getByRole("link", { name: "Score a communication" })
      .first()
      .click();
    await expect(page).toHaveURL(/\/communications\/new$/);
    const today = new Date().toISOString().slice(0, 10);
    const transcript = [
      `Customer Name: ${tried.name}`,
      `Date of Call: ${today}`,
      "---",
      "Agent: Hello, this is about the card we offered. Would you like to hear the details?",
      "Customer: Yes, I'm very interested! Please sign me up today and send me the details.",
    ].join("\n");
    await page.getByLabel(/transcript file/i).setInputFiles({
      name: "call.txt",
      mimeType: "text/plain",
      buffer: Buffer.from(transcript, "utf-8"),
    });
    await expect(page.getByTestId("extract-preview")).toContainText(
      `Customer name: ${tried.name}`,
    );
    await page.getByLabel(/^product/i).selectOption(code);
    await page.getByLabel(/^phone/i).fill(tried.phone);
    await page
      .getByRole("button", { name: /score the communication/i })
      .click();
    await expect(page).toHaveURL(/\/communications\/[0-9a-f-]{36}$/, {
      timeout: 20_000,
    });
    await expect(page.getByTestId("decision-pill")).toHaveText(
      /interested — continue/i,
      { timeout: 20_000 },
    );

    // The same row, now Interested, links the decision.
    await openStatus(page, "interested");
    const decidedRow = page
      .getByTestId("status-table")
      .getByRole("row")
      .filter({ hasText: tried.name });
    await expect(decidedRow).toHaveCount(1);
    await expect(decidedRow.getByTestId("status-pill")).toHaveText(
      "Interested",
    );
    await expect(decidedRow).toContainText("0 / 2");
    const decision = decidedRow.getByTestId("status-decision-link");
    await expect(decision).toHaveText("Interested");
    await expect(decision).toHaveAttribute(
      "href",
      /^\/review\/decisions\/[0-9a-f-]{36}$/,
    );
    await expect(reachedRow).toHaveCount(0);

    // The decision's page shows the pair's status line.
    await decision.click();
    await expect(page).toHaveURL(/\/review\/decisions\/[0-9a-f-]{36}$/);
    await expect(page.getByTestId("review-title")).toHaveText(tried.name);
    const pairStatus = page.getByTestId("pair-status");
    await expect(pairStatus.getByTestId("status-pill")).toHaveText(
      "Interested",
    );
    await expect(pairStatus.getByTestId("pair-status-attempts")).toHaveText(
      "2 attempts, 0 connected",
    );
  });
});
