/*
 * Batches (ADR-0025, slice 3.1): a JSONL file uploaded through the page,
 * followed live to the end, its records' outcomes, the communications it
 * created; a batch whose record is an identity conflict, retried (slice
 * 3.2); then a batch sent through the API and left open, cancelled from its
 * page. The worker ingests and scores the uploaded records, so a batch
 * takes a few seconds, more under parallel journeys; the open batch takes no
 * worker time, so its cancel never races the worker.
 */
import { expect, type Locator, type Page, test } from "@playwright/test";

const email = process.env.E2E_EMAIL ?? "e2e@intentguard.local";
const password = process.env.E2E_PASSWORD ?? "e2e-password-change-me";

/** How long a batch may take to complete: every record ingested, every communication scored. */
const BATCH_TIMEOUT = 90_000;

async function login(page: Page, next: string) {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  await page.getByLabel(/email/i).fill(email);
  await page.getByLabel(/password/i).fill(password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(new RegExp(`${next.replace(/\//g, "\\/")}$`));
}

/**
 * The shown copy of an element. Next keeps a page it left recently in the
 * document, hidden, which a test id would find too: two batches' pages, or
 * the list beside a batch's page.
 */
function shown(page: Page, testId: string): Locator {
  return page.getByTestId(testId).filter({ visible: true });
}

/** One record of a batch file, in communication import format v1. */
type BatchRecord = Record<string, string>;

/** A JSONL batch file: one record per line. */
function jsonlFile(name: string, records: BatchRecord[]) {
  const lines = records.map((record) => JSON.stringify(record));
  return {
    name,
    mimeType: "application/jsonl",
    buffer: Buffer.from(`${lines.join("\n")}\n`, "utf-8"),
  };
}

/** A short call in which the customer asks to go ahead: the transcript a record carries. */
function transcript(who: string, says: string): string {
  return [
    `Agent: Hello ${who}, this is about the card we offered. Would you like the details?`,
    `Customer: ${says}`,
  ].join("\n");
}

/** The batches list, through the sidebar: a batch's page has a "Batches" breadcrumb too. */
async function openBatches(page: Page) {
  await page
    .getByRole("link", { name: "Batches", exact: true })
    .first()
    .click();
  await expect(page).toHaveURL(/\/batches$/);
}

/**
 * Uploads `file` as a batch named `name` whose records take `campaign`, and
 * waits for the batch's page. The upload page is reached through the
 * sidebar and the Upload button, client-side navigations: a full load
 * followed at once by the upload can hand the file to the input before the
 * form has hydrated, and the change is lost.
 */
async function uploadBatch(
  page: Page,
  file: ReturnType<typeof jsonlFile>,
  campaign: string,
  name: string,
) {
  await openBatches(page);
  await page.getByRole("link", { name: "Upload batch" }).click();
  await expect(page).toHaveURL(/\/batches\/new$/);
  const form = page.getByTestId("batch-upload-form");
  await form.getByLabel("Batch file").setInputFiles(file);
  await form.getByLabel("Name (optional)").fill(name);
  // The options arrive with the campaigns and products: selectOption waits for them.
  await form
    .getByLabel("Campaign", { exact: true })
    .selectOption({ label: campaign });
  await form.getByRole("button", { name: "Upload batch" }).click();
  await expect(page).toHaveURL(/\/batches\/[0-9a-f-]{36}$/);
  await expect(shown(page, "batch-title")).toHaveText(name);
}

/**
 * Sends `records` through the API as a batch named `name` and leaves it
 * open: no worker touches a batch until it is finalized. The page's own
 * session makes the request, with the CSRF token a session write needs.
 */
async function createOpenBatch(
  page: Page,
  name: string,
  productCode: string,
  records: Record<string, unknown>[],
): Promise<string> {
  const csrf = await page.request.get("/api/v1/csrf");
  expect(csrf.ok()).toBe(true);
  const token: string = (await csrf.json()).data.csrf_token;
  const created = await page.request.post("/api/v1/batches", {
    headers: { "X-CSRFToken": token },
    data: {
      name,
      defaults: { product_code: productCode },
      records,
      finalize: false,
    },
  });
  expect(created.status()).toBe(201);
  const body = await created.json();
  expect(body.data.status).toBe("open");
  return body.data.id;
}

/** The shown batch page's records with one outcome. */
function recordsWith(page: Page, outcome: string): Locator {
  return shown(page, "batch-records").locator(
    `[data-testid="batch-record"][data-outcome="${outcome}"]`,
  );
}

test.describe("batches journey", () => {
  test("upload a batch, watch it complete, read each record's outcome and open what it created; retry a conflict; cancel an open batch", async ({
    page,
  }) => {
    // Three waits on the worker (the upload, then the conflict before and
    // after its retry), at most BATCH_TIMEOUT each, and the pages between.
    test.setTimeout(BATCH_TIMEOUT * 3 + 90_000);
    // Random as well as timed: copies of this journey (`--repeat-each`) can
    // start in the same millisecond.
    const stamp = `${Date.now().toString(36)}${Math.floor(
      Math.random() * 46_656,
    )
      .toString(36)
      .padStart(3, "0")}`;
    // 1…: no other journey starts a phone with 1 (they use 2 to 9), and
    // these can run in the same millisecond.
    const digits = `1${Date.now().toString().slice(-5)}${Math.floor(Math.random() * 900 + 100)}`;
    const phone = (last: number) => `+91 ${digits}${last}`;
    // The second customer's email: with the first customer's phone, a conflict.
    const secondEmail = `e2e-batch-${stamp}-second@example.com`;
    const code = `batches-${stamp}`;
    const productName = `Batches product ${stamp}`;
    const campaign = `${productName} · Default`;
    const people = {
      first: `E2E batch ${stamp} first`,
      second: `E2E batch ${stamp} second`,
      nobody: `E2E batch ${stamp} nobody`,
      both: `E2E batch ${stamp} both`,
      waiting: `E2E batch ${stamp} waiting`,
    };

    // A product whose default campaign takes every record: none names its own.
    await login(page, "/products");
    await page.getByLabel(/^code/i).fill(code);
    await page.getByLabel(/^name/i).fill(productName);
    await page.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);

    // 1. Four records: a new customer's call; the same call again, with the
    //    same interaction ref; a call that names no phone and no email; and
    //    another new customer's call.
    const first: BatchRecord = {
      text: transcript(
        people.first,
        "Yes, I'm very interested! Please sign me up today.",
      ),
      phone: phone(1),
      full_name: people.first,
      interaction_ref: `e2e-batch-${stamp}-1`,
    };
    const name = `E2E batch ${stamp}`;
    await uploadBatch(
      page,
      jsonlFile(`calls-${stamp}.jsonl`, [
        first,
        { ...first },
        {
          text: transcript(people.nobody, "Yes, send me the details."),
          full_name: people.nobody,
          interaction_ref: `e2e-batch-${stamp}-3`,
        },
        {
          text: transcript(people.second, "Yes, that sounds good, go ahead."),
          phone: phone(2),
          email: secondEmail,
          full_name: people.second,
          interaction_ref: `e2e-batch-${stamp}-4`,
        },
      ]),
      campaign,
      name,
    );

    // The page follows the batch until every record is settled and every
    // communication it created is scored.
    const heading = shown(page, "batch-heading");
    await expect(heading.getByTestId("batch-status")).toHaveText("Completed", {
      timeout: BATCH_TIMEOUT,
    });
    const progress = shown(page, "batch-progress-card");
    await expect(progress.getByTestId("batch-count-created")).toHaveText("2");
    await expect(progress.getByTestId("batch-count-duplicate")).toHaveText("1");
    await expect(progress.getByTestId("batch-count-rejected")).toHaveText("1");
    await expect(progress.getByTestId("batch-count-pending")).toHaveText("0");
    await expect(progress.getByTestId("batch-scoring-scored")).toHaveText("2");
    await expect(progress.getByTestId("batch-settled")).toHaveText(
      "4 of 4 records settled",
    );
    await expect(shown(page, "batch-summary")).toContainText(
      `calls-${stamp}.jsonl`,
    );
    await expect(shown(page, "batch-defaults")).toContainText(
      `Campaign: ${campaign}`,
    );

    // The records list its outcomes: which of the two identical calls was
    // stored first is the worker's choice, so neither is named here.
    await expect(recordsWith(page, "created")).toHaveCount(2);
    await expect(recordsWith(page, "duplicate")).toHaveCount(1);
    const rejected = recordsWith(page, "rejected");
    await expect(rejected).toHaveCount(1);
    // The rejected record is the third line, and names the field at fault.
    await expect(rejected.getByRole("cell").nth(1)).toHaveText("Line 3");
    await expect(rejected.getByTestId("record-problems")).toContainText(
      "phone",
    );

    // 2. The batch's communications: the two it created, and nothing else.
    //    The page header's link, which a role query finds on the shown page.
    await page
      .getByRole("link", { name: "View the batch's communications" })
      .click();
    await expect(page).toHaveURL(/\/communications\?batch=[0-9a-f-]{36}$/);
    await expect(shown(page, "batch-filter")).toBeVisible();
    const calls = shown(page, "communications-table").getByRole("row");
    // The header row and the two calls.
    await expect(calls).toHaveCount(3);
    await expect(calls.filter({ hasText: people.first })).toHaveCount(1);
    await expect(calls.filter({ hasText: people.second })).toHaveCount(1);
    await page.goBack();
    await expect(page).toHaveURL(/\/batches\/[0-9a-f-]{36}$/);

    // 3. A created record opens its communication, which names its batch.
    const batchPath = new URL(page.url()).pathname;
    const created = recordsWith(page, "created").first();
    const link = created.getByRole("link", { name: "Open the communication" });
    const href = (await link.getAttribute("href")) ?? "";
    expect(href).toMatch(/^\/communications\/[0-9a-f-]{36}$/);
    await link.click();
    await expect(page).toHaveURL(new RegExp(`${href}$`));
    await expect(shown(page, "communication-title")).toContainText(
      `E2E batch ${stamp}`,
    );
    await expect(
      shown(page, "batch-origin").getByRole("link", {
        name: `batch ${name}`,
        exact: true,
      }),
    ).toHaveAttribute("href", batchPath);

    // 4. A record naming the first customer's phone and the second's email
    //    is refused as an identity conflict, recorded for review. Retried
    //    without a verdict, it is refused again: the batch processes again,
    //    and completes again, the conflict still there.
    const conflictName = `E2E batch ${stamp} conflict`;
    await uploadBatch(
      page,
      jsonlFile(`conflict-${stamp}.jsonl`, [
        {
          text: transcript(people.both, "Yes, I want it, call me back."),
          phone: phone(1),
          email: secondEmail,
          full_name: people.both,
          interaction_ref: `e2e-batch-${stamp}-conflict`,
        },
      ]),
      campaign,
      conflictName,
    );
    const conflictStatus = shown(page, "batch-heading").getByTestId(
      "batch-status",
    );
    await expect(conflictStatus).toHaveText("Completed", {
      timeout: BATCH_TIMEOUT,
    });
    const conflictProgress = shown(page, "batch-progress-card");
    await expect(
      conflictProgress.getByTestId("batch-count-identity_conflict"),
    ).toHaveText("1");
    await expect(
      recordsWith(page, "identity_conflict").getByRole("link", {
        name: /^identity conflict /,
      }),
    ).toHaveAttribute("href", /^\/review\/conflicts\/[0-9a-f-]{36}$/);
    await page.getByRole("button", { name: "Retry failed records" }).click();
    const retryDialog = page.getByTestId("retry-batch-dialog");
    await expect(retryDialog).toContainText(
      "1 record is an identity conflict.",
    );
    await expect(
      retryDialog.getByRole("link", { name: "review queue" }),
    ).toHaveAttribute("href", "/review?tab=conflicts");
    const retryAnswer = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        new URL(response.url()).pathname.endsWith("/retry"),
    );
    await retryDialog
      .getByRole("button", { name: "Retry the failures" })
      .click();
    // The record was queued again: a retry that took nothing up would say 0.
    const retried = await (await retryAnswer).json();
    expect(retried.data.records).toBeGreaterThanOrEqual(1);
    await expect(retryDialog).toHaveCount(0);
    // Processing again, followed live to its new end.
    await expect(conflictStatus).toHaveText("Completed", {
      timeout: BATCH_TIMEOUT,
    });
    await expect(
      conflictProgress.getByTestId("batch-count-identity_conflict"),
    ).toHaveText("1");
    await expect(
      page.getByRole("button", { name: "Retry failed records" }),
    ).toBeVisible();

    // 5. A batch sent through the API and not finalized: it stays open, so
    //    its page offers the cancel, every time.
    const openName = `E2E batch ${stamp} open`;
    const openId = await createOpenBatch(
      page,
      openName,
      code,
      [1, 2, 3].map((i) => ({
        text: transcript(people.waiting, `Call ${i}: yes, tell me more.`),
        customer: { phone: phone(3), full_name: people.waiting },
        interaction_ref: `e2e-batch-${stamp}-open-${i}`,
      })),
    );
    await openBatches(page);
    await shown(page, "batches-table")
      .getByRole("link", { name: openName, exact: true })
      .click();
    await expect(page).toHaveURL(new RegExp(`/batches/${openId}$`));
    const status = shown(page, "batch-heading").getByTestId("batch-status");
    await expect(status).toHaveText("Open");
    await expect(shown(page, "batch-summary")).toContainText("API");

    await page.getByRole("button", { name: "Cancel batch" }).click();
    const dialog = page.getByTestId("cancel-batch-dialog");
    await expect(dialog).toContainText(
      "3 records are still waiting to be ingested.",
    );
    await dialog.getByRole("button", { name: "Cancel the batch" }).click();
    await expect(dialog).toHaveCount(0);

    // Cancelled: every record was still waiting, so every one is cancelled,
    // with the reason; the button goes, and focus rests on the heading.
    await expect(status).toHaveText("Cancelled");
    const stopped = shown(page, "batch-progress-card");
    await expect(stopped.getByTestId("batch-count-cancelled")).toHaveText("3");
    await expect(stopped.getByTestId("batch-count-pending")).toHaveText("0");
    await expect(stopped.getByTestId("batch-follow")).toHaveAttribute(
      "data-follow",
      "none",
    );
    await expect(recordsWith(page, "cancelled")).toHaveCount(3);
    await expect(
      recordsWith(page, "cancelled").filter({
        hasNotText: "Cancelled before it was ingested",
      }),
    ).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "Cancel batch" }),
    ).toHaveCount(0);
    await expect(shown(page, "batch-heading")).toBeFocused();

    // 6. The list shows the batches, each with its status.
    await openBatches(page);
    const rows = shown(page, "batches-table").getByTestId("batch-row");
    const done = rows.filter({
      has: page.getByRole("link", { name, exact: true }),
    });
    await expect(done.getByTestId("batch-status")).toHaveText("Completed");
    await expect(done.getByTestId("row-count-created")).toHaveText("2 created");
    const cancelled = rows.filter({
      has: page.getByRole("link", { name: openName, exact: true }),
    });
    await expect(cancelled.getByTestId("batch-status")).toHaveText("Cancelled");
    const conflicted = rows.filter({
      has: page.getByRole("link", { name: conflictName, exact: true }),
    });
    await expect(conflicted.getByTestId("batch-status")).toHaveText(
      "Completed",
    );
    await expect(
      conflicted.getByTestId("row-count-identity_conflict"),
    ).toHaveText("1 conflict");
  });
});
