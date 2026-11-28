import { expect, type Page, test } from "@playwright/test";

const owner = {
  email: process.env.E2E_EMAIL ?? "e2e@intentguard.local",
  password: process.env.E2E_PASSWORD ?? "e2e-password-change-me",
};
const reviewer = {
  email: process.env.E2E_REVIEWER_EMAIL ?? "e2e-reviewer@intentguard.local",
  password: process.env.E2E_REVIEWER_PASSWORD ?? "e2e-reviewer-password-1",
};

type Account = typeof owner;

async function login(page: Page, next: string, account: Account) {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  await page.getByLabel(/email/i).fill(account.email);
  await page.getByLabel(/password/i).fill(account.password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(new RegExp(`${next.replace(/\//g, "\\/")}$`));
}

interface Call {
  product: string;
  name: string;
  /** The customer's identifiers: a phone, an email, or both. */
  phone?: string;
  email?: string;
  /** The customer's only turn: it alone is scored. */
  customerSays: string;
}

interface ScoredCall {
  /** The communication's page. */
  path: string;
  mid: string;
}

/** The decision pill in the heading of the communication page for `name`'s call. */
function headerPill(page: Page, name: string) {
  return page
    .getByRole("heading", { level: 1 })
    .filter({ hasText: name })
    .getByTestId("decision-pill");
}

/**
 * Fills "Score a communication" with a call and submits it. The page is reached through
 * the sidebar, a client-side navigation: a full load followed at once by the
 * upload can hand the file to the input before the form has hydrated, and the
 * change is lost.
 */
async function submitCall(page: Page, call: Call): Promise<void> {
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
    `Customer: ${call.customerSays}`,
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
  // Always set, never left over: a recently visited Score a communication page can stay
  // mounted with the previous call's identity still in its form, and the
  // preview fills only fields that are empty.
  await form.getByLabel(/^customer name/i).fill(call.name);
  await form.getByLabel(/^phone/i).fill(call.phone ?? "");
  await form.getByLabel(/^customer email/i).fill(call.email ?? "");
  await form.getByRole("button", { name: /score the communication/i }).click();
}

/** Uploads a call on "Score a communication" and waits on its page for the decision `pill` names. */
async function scoreCall(
  page: Page,
  call: Call,
  pill: RegExp,
): Promise<ScoredCall> {
  await submitCall(page, call);

  await expect(page).toHaveURL(/\/communications\/[0-9a-f-]{36}$/, {
    timeout: 20_000,
  });
  // Scoped to this call's heading: while the page transitions, the previous
  // communication's heading, pill included, can still be in the document.
  await expect(headerPill(page, call.name)).toHaveText(pill, {
    timeout: 20_000,
  });
  const customer = await page
    .getByTestId("communication-title")
    .getByRole("link")
    .getAttribute("href");
  const mid = customer?.split("/").pop() ?? "";
  expect(mid).toMatch(/^MID-\d+$/);
  return { path: new URL(page.url()).pathname, mid };
}

test.describe("review journey", () => {
  test("a bare reply is reviewed from the queue, an interested call is overridden, both are audited", async ({
    page,
    browser,
  }) => {
    // Two people, two uploads that wait for the worker: more than one page's time.
    test.slow();
    const stamp = Date.now().toString(36);
    // Distinct from the other journeys' numbers (8…, 9…), which can run in the same millisecond.
    const digits = `${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 900 + 100)}`;
    const product = `review-${stamp}`;
    const bareName = `E2E review ${stamp}`;
    const keenName = `E2E override ${stamp}`;

    // 1. The owner creates a product and uploads a bare "Yes.": the bare-reply
    //    guard abstains and the decision waits for review.
    await login(page, "/products", owner);
    await page.getByLabel(/^code/i).fill(product);
    await page.getByLabel(/^name/i).fill(`Review product ${stamp}`);
    await page.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);
    const bare = await scoreCall(
      page,
      { product, name: bareName, phone: `7${digits}`, customerSays: "Yes." },
      /needs review/i,
    );

    const reviewerContext = await browser.newContext();
    try {
      // 2. The reviewer finds the item in the queue, takes it and decides it.
      const queuePage = await reviewerContext.newPage();
      await login(queuePage, "/review", reviewer);
      await expect(queuePage.getByTestId("review-open-count")).toBeVisible();
      await queuePage.getByLabel("Find a customer").fill(bareName);
      await queuePage
        .getByRole("button", { name: "Search", exact: true })
        .click();
      const row = queuePage
        .getByTestId("review-queue-table")
        .getByRole("row")
        .filter({ hasText: bareName });
      await expect(row).toHaveCount(1);
      await expect(row).toContainText(bare.mid);
      await row.getByRole("link", { name: "Review", exact: true }).click();

      await expect(queuePage).toHaveURL(
        /\/review\/decisions\/[0-9a-f-]{36}\?communication=[0-9a-f-]{36}$/,
      );
      await expect(queuePage.getByTestId("review-title")).toHaveText(bareName);
      await expect(queuePage.getByTestId("decision-pill")).toHaveText(
        /needs review/i,
      );
      await expect(queuePage.getByTestId("transcript")).toContainText(
        "Customer: Yes.",
      );
      const assignment = queuePage.getByTestId("review-assignment");
      await assignment.getByRole("button", { name: "Assign to me" }).click();
      await expect(assignment).toContainText("Assigned to you");

      const form = queuePage.getByTestId("review-form");
      await form.getByRole("radio", { name: /not interested/i }).check();
      // The label follows the verdict.
      const label = form.getByLabel("Label", { exact: true });
      await expect(label).toHaveValue("DISENGAGED");
      await label.selectOption("DISENGAGED");
      await form
        .getByLabel(/^note/i)
        .fill("A yes to the time of the call, not to the offer.");
      await form.getByRole("button", { name: "Record verdict" }).click();
      const result = queuePage.getByTestId("review-result");
      await expect(result.getByTestId("review-result-pill")).toHaveText(
        /not interested — stop/i,
      );

      // 3. The item has left the queue; the communication shows the verdict and who gave it.
      await result.getByRole("link", { name: "Back to the queue" }).click();
      await expect(queuePage).toHaveURL(/\/review$/);
      await queuePage.getByLabel("Find a customer").fill(bareName);
      await queuePage
        .getByRole("button", { name: "Search", exact: true })
        .click();
      await expect(queuePage.getByTestId("review-queue-empty")).toBeVisible();

      await page.goto(bare.path);
      await expect(headerPill(page, bareName)).toHaveText(
        /not interested — stop/i,
      );
      await expect(page.getByTestId("decision-author")).toHaveText(
        `Reviewed by ${reviewer.email}`,
      );
      await expect(page.getByTestId("decision-history")).toContainText(
        "Reviewed",
      );

      // 4. An interested call is decided by the engine; the reviewer overrides it.
      const keen = await scoreCall(
        page,
        {
          product,
          name: keenName,
          phone: `6${digits}`,
          customerSays:
            "Yes, I'm very interested! Please sign me up today and send me the details.",
        },
        /interested — continue/i,
      );
      await queuePage.goto(keen.path);
      await expect(headerPill(queuePage, keenName)).toHaveText(
        /interested — continue/i,
      );
      await queuePage
        .getByRole("button", { name: "Override decision" })
        .click();
      const dialog = queuePage.getByTestId("override-dialog");
      // It starts from the verdict that changes the decision.
      await expect(
        dialog.getByRole("radio", { name: /not interested/i }),
      ).toBeChecked();
      await dialog
        .getByLabel("Reason", { exact: true })
        .fill("The customer emailed later to ask us to stop calling.");
      await dialog
        .getByRole("button", { name: "Override", exact: true })
        .click();
      await expect(dialog).toBeHidden();
      await expect(headerPill(queuePage, keenName)).toHaveText(
        /not interested — stop/i,
      );
      await expect(queuePage.getByTestId("decision-author")).toHaveText(
        `Overridden by ${reviewer.email}`,
      );

      // 5. The owner finds both verdicts in the audit log, each linked to its communication.
      await page.goto("/settings/audit");
      const action = page.getByLabel(/^action/i);
      await action.selectOption("review.recorded");
      const recorded = page
        .getByTestId("audit-table")
        .getByRole("row")
        .filter({ hasText: bare.mid });
      await expect(recorded).toHaveCount(1);
      await expect(recorded).toContainText("review.recorded");
      await expect(
        recorded.getByRole("link", { name: bare.mid }),
      ).toHaveAttribute("href", bare.path);

      await action.selectOption("decision.overridden");
      const overridden = page
        .getByTestId("audit-table")
        .getByRole("row")
        .filter({ hasText: keen.mid });
      await expect(overridden).toHaveCount(1);
      await expect(overridden).toContainText("decision.overridden");
    } finally {
      await reviewerContext.close();
    }
  });

  test("an identity conflict is resolved as the same customer, then the owner merges the two", async ({
    page,
    browser,
  }) => {
    // Two people, three uploads (two wait for the worker) and a merge.
    test.slow();
    const stamp = Date.now().toString(36);
    // No other journey starts a phone with 3 (they use 4 to 9), and the email
    // is this run's alone: parallel runs cannot meet in one conflict.
    const phone = `3${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 900 + 100)}`;
    const email = `e2e-conflict-${stamp}-${Math.floor(Math.random() * 1e6)}@example.com`;
    const product = `conflict-${stamp}`;
    const productName = `Conflict product ${stamp}`;
    const phoneName = `E2E by phone ${stamp}`;
    const emailName = `E2E by email ${stamp}`;
    const keen =
      "Yes, I'm very interested! Please sign me up today and send me the details.";

    // 1. The owner creates a product, then uploads a call with the phone only
    //    (customer A) and one with the email only (customer B). A third, with
    //    both, is refused as an identity conflict; its notice links to the
    //    conflict's page.
    await login(page, "/products", owner);
    await page.getByLabel(/^code/i).fill(product);
    await page.getByLabel(/^name/i).fill(productName);
    await page.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);
    const a = await scoreCall(
      page,
      { product, name: phoneName, phone, customerSays: keen },
      /interested — continue/i,
    );
    const b = await scoreCall(
      page,
      { product, name: emailName, email, customerSays: keen },
      /interested — continue/i,
    );
    expect(b.mid).not.toBe(a.mid);

    await submitCall(page, {
      product,
      name: `E2E by both ${stamp}`,
      phone,
      email,
      customerSays: keen,
    });
    const notice = page.getByTestId("ingest-notice");
    await expect(notice).toContainText(/different customers/i);
    const conflictLink = notice.getByRole("link", {
      name: /identity conflict/i,
    });
    await expect(conflictLink).toHaveAttribute(
      "href",
      /^\/review\/conflicts\/[0-9a-f-]{36}$/,
    );
    const conflictPath = (await conflictLink.getAttribute("href")) ?? "";
    // Refused: nothing was stored, so the form stays.
    await expect(page).toHaveURL(/\/communications\/new$/);

    const reviewerContext = await browser.newContext();
    try {
      // 2. The reviewer finds the conflict on the queue's conflicts tab, takes
      //    it and resolves it as the same customer, A surviving.
      const reviewerPage = await reviewerContext.newPage();
      await login(reviewerPage, "/review", reviewer);
      await reviewerPage
        .getByRole("tab", { name: /^identity conflicts/i })
        .click();
      // The search matches a candidate's MID or name.
      const conflicts = reviewerPage.getByTestId("conflict-queue");
      await conflicts.getByLabel("Find a customer").fill(a.mid);
      await conflicts
        .getByRole("button", { name: "Search", exact: true })
        .click();
      const row = conflicts
        .getByTestId("conflict-queue-table")
        .getByRole("row")
        .filter({ hasText: b.mid });
      await expect(row).toHaveCount(1);
      await expect(row).toContainText(email);
      await row.getByRole("link", { name: "Open", exact: true }).click();

      await expect(reviewerPage).toHaveURL(new RegExp(`${conflictPath}$`));
      await expect(
        reviewerPage.getByTestId("conflict-submitted"),
      ).toContainText(email);
      await expect(reviewerPage.getByTestId("conflict-candidate")).toHaveCount(
        2,
      );
      const assignment = reviewerPage
        .getByTestId("conflict-queue-status")
        .getByTestId("review-assignment");
      await assignment.getByRole("button", { name: "Assign to me" }).click();
      await expect(assignment).toContainText("Assigned to you");

      const form = reviewerPage.getByTestId("conflict-form");
      await form.getByRole("radio", { name: "Same customer" }).check();
      await form.getByLabel("Survivor").selectOption(a.mid);
      await form
        .getByLabel(/^note/i)
        .fill("One person: the email is new, the phone is the same.");
      await form.getByRole("button", { name: "Record verdict" }).click();
      const resolution = reviewerPage.getByTestId("conflict-resolution");
      await expect(resolution.getByTestId("conflict-verdict")).toHaveText(
        "Same customer",
      );
      await expect(resolution.getByTestId("conflict-survivor")).toHaveText(
        a.mid,
      );
      // Reviewers resolve; owners and admins merge.
      await expect(resolution.getByTestId("merge-pending")).toBeVisible();
      await expect(
        reviewerPage.getByRole("button", { name: /^merge/i }),
      ).toHaveCount(0);

      // 3. The owner opens the conflict and merges B into A through the dialog.
      await page.goto(conflictPath);
      await expect(page.getByTestId("conflict-verdict")).toHaveText(
        "Same customer",
      );
      await page
        .getByRole("button", { name: `Merge ${b.mid} into ${a.mid}` })
        .click();
      const dialog = page.getByTestId("merge-dialog");
      await dialog
        .getByLabel(/^note/i)
        .fill("Confirmed with the customer: one person.");
      await dialog.getByRole("button", { name: "Merge", exact: true }).click();
      await expect(dialog).toBeHidden();
      await expect(page.getByTestId("merge-done")).toContainText(
        `Merged: ${b.mid} now shows under ${a.mid}.`,
      );

      // 4. B's page says where it went; A's lists B among its merged customers.
      await page.goto(`/customers/${b.mid}`);
      const merged = page.getByTestId("merged-notice");
      await expect(merged).toContainText(`Merged into ${a.mid}`);
      await merged.getByRole("link", { name: a.mid }).click();
      await expect(page).toHaveURL(new RegExp(`/customers/${a.mid}$`));
      await expect(page.getByTestId("merged-mids")).toContainText(b.mid);

      // A's communications cover the merge group: both calls.
      await page.getByRole("link", { name: "Communications" }).first().click();
      await expect(page).toHaveURL(/\/communications$/);
      await page.getByLabel("Customer MID").fill(a.mid);
      await page.getByRole("button", { name: "Filter", exact: true }).click();
      const calls = page.getByTestId("communications-table").getByRole("row");
      await expect(calls.filter({ hasText: phoneName })).toHaveCount(1);
      await expect(calls.filter({ hasText: emailName })).toHaveCount(1);

      // The product's campaign has one status row, A's: B's pair collapsed into it.
      await page.getByRole("link", { name: "Customer status" }).first().click();
      await expect(page).toHaveURL(/\/status$/);
      await page
        .getByLabel("Campaign")
        .selectOption({ label: `${productName} · Default` });
      const statuses = page.getByTestId("status-table").locator("tbody tr");
      await expect(statuses).toHaveCount(1);
      await expect(statuses).toContainText(a.mid);
    } finally {
      await reviewerContext.close();
    }
  });
});
