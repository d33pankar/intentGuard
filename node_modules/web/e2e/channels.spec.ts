import { expect, type Locator, type Page, test } from "@playwright/test";

const owner = {
  email: process.env.E2E_EMAIL ?? "e2e@intentguard.local",
  password: process.env.E2E_PASSWORD ?? "e2e-password-change-me",
};

async function login(page: Page, next: string) {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  await page.getByLabel(/email/i).fill(owner.email);
  await page.getByLabel(/password/i).fill(owner.password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(new RegExp(`${next.replace(/\//g, "\\/")}$`));
}

/** What is on screen: a page left a moment ago can stay in the document, hidden. */
function shown(page: Page, testId: string): Locator {
  return page.getByTestId(testId).filter({ visible: true });
}

/** Follows a sidebar link: a client-side navigation, so the page is interactive at once. */
async function openFromSidebar(page: Page, name: string, path: RegExp) {
  await page.getByRole("link", { name, exact: true }).first().click();
  await expect(page).toHaveURL(path);
}

async function openScorePage(page: Page): Promise<Locator> {
  await openFromSidebar(
    page,
    "Score a communication",
    /\/communications\/new$/,
  );
  return shown(page, "ingest-form");
}

/**
 * Sets every field the customer card holds, never left over from a recently
 * visited form: the page can stay mounted with an earlier submission's values.
 */
async function fillCustomer(
  form: Locator,
  customer: { product: string; name: string; email: string; date: RegExp },
) {
  await form.getByLabel(/^product/i).selectOption(customer.product);
  await form.getByLabel(/^customer name/i).fill(customer.name);
  await form.getByLabel(/^phone/i).fill("");
  await form.getByLabel(/^customer email/i).fill(customer.email);
  await form.getByLabel(/^existing customer mid/i).fill("");
  await form.getByLabel(customer.date).fill("");
}

/** The decision pill in the heading of the communication page whose title names `name`. */
function headerPill(page: Page, name: string): Locator {
  return page
    .getByRole("heading", { level: 1 })
    .filter({ hasText: name })
    .getByTestId("decision-pill");
}

/** The MID the heading of the communication page titled `heading` links its customer to. */
async function titledMid(page: Page, heading: string): Promise<string> {
  const title = shown(page, "communication-title").filter({
    hasText: heading,
  });
  await expect(title).toHaveCount(1, { timeout: 20_000 });
  const href = await title.getByRole("link").getAttribute("href");
  const mid = href?.split("/").pop() ?? "";
  expect(mid).toMatch(/^MID-\d+$/);
  return mid;
}

/**
 * A customer's reply as a mail client sends it: the reply, the agent's mail
 * it quotes ("On ... wrote:" and `>` lines), and an attachment, which is
 * counted and never read. Its Date is a day back: a future date is refused.
 */
function replyEml(stamp: string, from: string, name: string): Buffer {
  const sent = new Date(Date.now() - 24 * 60 * 60 * 1000).toUTCString();
  const boundary = `b-${stamp}`;
  return Buffer.from(
    [
      `From: ${name} <${from}>`,
      "To: Offers <offers@bank.example>",
      "Subject: Re: Our savings plan",
      `Date: ${sent}`,
      `Message-ID: <${stamp}.reply@example.com>`,
      "MIME-Version: 1.0",
      `Content-Type: multipart/mixed; boundary="${boundary}"`,
      "",
      `--${boundary}`,
      "Content-Type: text/plain; charset=utf-8",
      "",
      "Yes, I'm very interested! Please sign me up today and send me the details.",
      "",
      `On ${sent}, Offers <offers@bank.example> wrote:`,
      "> Would you like to hear about our savings plan?",
      "> Reply to this email and we will call you back.",
      "",
      `--${boundary}`,
      'Content-Type: application/pdf; name="terms.pdf"',
      'Content-Disposition: attachment; filename="terms.pdf"',
      "Content-Transfer-Encoding: base64",
      "",
      "JVBERi0xLjQKJcTl8uXrp/Og0MTGCg==",
      "",
      `--${boundary}--`,
      "",
    ].join("\r\n"),
    "utf-8",
  );
}

/**
 * Submits a communication as JSON through the page's own session, with the
 * CSRF token a session write needs, waiting up to 10 s for its scoring. The
 * score page posts to a product's default campaign, which decides per
 * communication; a windowed campaign is named here by id.
 */
async function submitCommunication(
  page: Page,
  body: Record<string, unknown>,
): Promise<{ id: string; mid: string }> {
  const csrf = await page.request.get("/api/v1/csrf");
  expect(csrf.ok(), `GET /api/v1/csrf answered ${csrf.status()}`).toBe(true);
  const token: string = (await csrf.json()).data.csrf_token;
  const created = await page.request.post("/api/v1/communications?wait=10", {
    headers: { "X-CSRFToken": token },
    data: body,
  });
  expect(
    [201, 202],
    `POST /api/v1/communications answered ${created.status()}`,
  ).toContain(created.status());
  const { communication } = (await created.json()).data;
  return { id: communication.id, mid: communication.customer.mid };
}

/** The decision history's row of a version in a window, not the input lines inside it. */
function historyRow(page: Page, window: string, version: number): Locator {
  return shown(page, "decision-history").locator(
    `li[data-window="${window}"][data-version="${version}"]`,
  );
}

test.describe("channels journey", () => {
  test("an emailed reply is scored without the mail it quotes, on its sender's customer; a feedback form is scored on its words", async ({
    page,
  }) => {
    // Three submissions that each wait for the worker: more than one page's time.
    test.slow();
    const stamp = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
    const product = `chan-${stamp}`;
    const name = `E2E email ${stamp}`;
    const sender = `e2e-reply-${stamp}@example.com`;
    const formName = `E2E form ${stamp}`;
    const formEmail = `e2e-form-${stamp}@example.com`;

    await login(page, "/products");
    const productForm = shown(page, "product-form");
    await productForm.getByLabel(/^code/i).fill(product);
    await productForm.getByLabel(/^name/i).fill(`Channels product ${stamp}`);
    await productForm.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);

    // 1. A call makes the customer, known by the address they will email from.
    let form = await openScorePage(page);
    await form.getByRole("tab", { name: "Call" }).click();
    await form
      .getByLabel(/or paste the transcript/i)
      .fill(
        [
          "Agent: Hello, this is about our savings plan. Shall I email you the details?",
          "Customer: Yes, email them to me, please.",
        ].join("\n"),
      );
    await fillCustomer(form, {
      product,
      name,
      email: sender,
      date: /^date of call/i,
    });
    await form
      .getByRole("button", { name: /score the communication/i })
      .click();
    await expect(page).toHaveURL(/\/communications\/[0-9a-f-]{36}$/, {
      timeout: 20_000,
    });
    const mid = await titledMid(page, `Call with ${name}`);

    // 2. Their emailed reply: previewed, then scored on the reply alone,
    //    on the customer its sender names.
    form = await openScorePage(page);
    await form.getByRole("tab", { name: "Email" }).click();
    await form.getByLabel(/^product/i).selectOption(product);
    // What the call left in the form goes when the file is chosen: the
    // sender names the customer and the Date dates the reply.
    await form.getByLabel("Message file (.eml)").setInputFiles({
      name: "reply.eml",
      mimeType: "message/rfc822",
      buffer: replyEml(stamp, sender, name),
    });
    // Each tab keeps its own preview: the call's stays, hidden.
    const preview = shown(page, "extract-preview");
    await expect(preview).toContainText("Found in the email");
    await expect(preview.getByTestId("email-sender")).toHaveText(sender);
    await expect(preview.getByTestId("email-attachments")).toContainText(
      "1 attachment",
    );
    // The attribution and the two quoted lines: counted, never shown.
    await expect(preview.getByTestId("email-quoted-lines")).toContainText(
      "3 lines of quoted thread or signature left out",
    );
    await expect(preview.getByTestId("email-reply")).toContainText(
      "the subject repeats ours and is left out",
    );
    await expect(form.getByLabel(/^customer email/i)).toHaveValue("");
    await expect(form.getByLabel(/^customer name/i)).toHaveValue("");
    await expect(form.getByLabel(/^date sent/i)).toHaveValue("");
    await expect(form.getByTestId("sender-hint")).toHaveText(
      `The sender, ${sender}, names the customer.`,
    );
    await form
      .getByRole("button", { name: /score the communication/i })
      .click();

    await expect(page).toHaveURL(/\/communications\/[0-9a-f-]{36}$/, {
      timeout: 20_000,
    });
    // The sender resolved the customer the call made.
    expect(await titledMid(page, `Email from ${name}`)).toBe(mid);
    await expect(headerPill(page, `Email from ${name}`)).toHaveText(
      /interested — continue/i,
      { timeout: 20_000 },
    );
    await expect(shown(page, "text-card-title")).toHaveText("Email reply");
    const reply = shown(page, "transcript");
    await expect(reply).toContainText(
      "Yes, I'm very interested! Please sign me up today and send me the details.",
    );
    // The agent's mail it quoted is not the customer's: never stored.
    await expect(reply).not.toContainText("wrote:");
    await expect(reply).not.toContainText("Would you like to hear");
    await expect(reply).not.toContainText("Subject:");
    await expect(shown(page, "email-attachments")).toContainText(
      "1 attachment · counted, never read or stored",
    );
    await expect(shown(page, "email-quoted-lines")).toContainText(
      "3 lines of quoted thread or signature left out",
    );

    // 3. A feedback form: its rating is kept, its words are scored, and the
    //    comment meets the opt-out rule.
    form = await openScorePage(page);
    await form.getByRole("tab", { name: "Feedback form" }).click();
    await form.getByLabel(/^rating/i).fill("2");
    await form.getByLabel(/^out of/i).fill("5");
    await form.getByLabel("Question 1").fill("How was our call?");
    await form.getByLabel("Answer 1").fill("The agent was polite.");
    await form.getByLabel(/^comment/i).fill("Please stop calling me.");
    await fillCustomer(form, {
      product,
      name: formName,
      email: formEmail,
      date: /^date submitted/i,
    });
    await form
      .getByRole("button", { name: /score the communication/i })
      .click();

    await expect(page).toHaveURL(/\/communications\/[0-9a-f-]{36}$/, {
      timeout: 20_000,
    });
    await expect(headerPill(page, `Feedback form from ${formName}`)).toHaveText(
      /not interested — stop/i,
      { timeout: 20_000 },
    );
    await expect(shown(page, "text-card-title")).toHaveText("Feedback form");
    await expect(shown(page, "form-rating")).toContainText(
      "Rating 2 out of 5 · stored as a number, not scored",
    );
    const answers = shown(page, "transcript");
    await expect(answers).toContainText("Agent: How was our call?");
    await expect(answers).toContainText("Customer: The agent was polite.");
    await expect(answers).toContainText("Customer: Please stop calling me.");
    await expect(shown(page, "evidence")).toContainText(
      "Explicit opt-out rule",
    );

    // 4. The list narrowed by channel.
    await openFromSidebar(page, "Communications", /\/communications$/);
    // The select, not the score page's channel tabs, which a page left a
    // moment ago can keep in the document.
    const channel = page
      .getByRole("combobox", { name: "Channel", exact: true })
      .filter({ visible: true });
    const filter = page
      .getByRole("button", { name: "Filter", exact: true })
      .filter({ visible: true });
    await channel.selectOption("form");
    await filter.click();
    const table = shown(page, "communications-table");
    const formRow = table.getByRole("row").filter({ hasText: formName });
    await expect(formRow).toHaveCount(1);
    await expect(formRow).toContainText("Feedback form");
    await expect(table.getByRole("row").filter({ hasText: name })).toHaveCount(
      0,
    );

    await channel.selectOption("email");
    await filter.click();
    const emailRow = table.getByRole("row").filter({ hasText: name });
    await expect(emailRow).toHaveCount(1);
    await expect(emailRow).toContainText("Email");
    await expect(
      table.getByRole("row").filter({ hasText: formName }),
    ).toHaveCount(0);
  });

  test("in a monthly campaign a call decides, and an email of the same month makes version 2 over both channels, superseding version 1", async ({
    page,
  }) => {
    // Two communications that each wait for the worker.
    test.slow();
    const stamp = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
    const product = `win-${stamp}`;
    const name = `E2E window ${stamp}`;
    const email = `e2e-window-${stamp}@example.com`;
    // Both in October 2026, in the past: a future event time is refused,
    // and "today" can cross into another month.
    const callTime = "2026-10-15T10:00:00Z";
    const emailTime = "2026-10-16T09:30:00Z";

    await login(page, "/products");
    const productForm = shown(page, "product-form");
    await productForm.getByLabel(/^code/i).fill(product);
    await productForm.getByLabel(/^name/i).fill(`Windows product ${stamp}`);
    await productForm.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);

    // 1. A monthly campaign: the form says what it does, and that it is fixed.
    const campaignForm = shown(page, "campaign-form");
    await campaignForm.getByLabel(/campaign name/i).fill(`Monthly ${stamp}`);
    await campaignForm.getByLabel(/window/i).selectOption("monthly");
    await expect(
      campaignForm.getByTestId("campaign-window-description"),
    ).toContainText("calendar month of the event time, in UTC");
    await expect(
      campaignForm.getByTestId("campaign-window-description"),
    ).toContainText("it cannot change later");
    await campaignForm.getByRole("button", { name: /add campaign/i }).click();
    await shown(page, "campaigns-table")
      .getByRole("link", { name: `Monthly ${stamp}` })
      .click();
    await expect(page).toHaveURL(/\/campaigns\/[0-9a-f-]{36}$/);
    await expect(shown(page, "campaign-window")).toHaveText("Monthly");
    const campaignId = new URL(page.url()).pathname.split("/").pop() ?? "";

    // 2. A call in October decides October: version 1, one input.
    const call = await submitCommunication(page, {
      campaign_id: campaignId,
      channel: "call",
      event_time: callTime,
      text: [
        "Agent: Hello, this is about our savings plan. Shall I send you the details?",
        `Customer: Yes, I'm interested, please send them. (${stamp})`,
      ].join("\n"),
      customer: { full_name: name, email },
    });
    await page.goto(`/communications/${call.id}`);
    await expect(shown(page, "decision-version")).toHaveText(
      "v1 · October 2026",
      { timeout: 20_000 },
    );
    const first = historyRow(page, "2026-10", 1);
    await expect(first.getByTestId("history-window")).toContainText(
      "October 2026",
    );
    await expect(first.getByTestId("decision-input")).toHaveCount(1);
    await expect(
      first.locator('[data-testid="decision-input"][data-channel="call"]'),
    ).toHaveCount(1);
    await expect(first.getByTestId("history-supersedes")).toHaveCount(0);

    // 3. The customer's email of the same month: October's version 2 fuses
    //    both channels and supersedes version 1.
    const reply = await submitCommunication(page, {
      campaign_id: campaignId,
      channel: "email",
      event_time: emailTime,
      text: `Yes, I'm very interested. Please sign me up and send me the forms. (${stamp})`,
      customer: { mid: call.mid },
    });
    expect(reply.mid).toBe(call.mid);
    await page.goto(`/communications/${reply.id}`);
    await expect(shown(page, "decision-version")).toHaveText(
      "v2 · October 2026",
      { timeout: 20_000 },
    );
    await expect(shown(page, "decision-window")).toContainText(
      "October 2026 · fused by average",
    );
    await expect(shown(page, "decision-case-note")).toContainText(
      "A verdict on this decision labels the case",
    );
    const second = historyRow(page, "2026-10", 2);
    await expect(second.getByTestId("decision-input")).toHaveCount(2);
    for (const channel of ["call", "email"]) {
      await expect(
        second.locator(
          `[data-testid="decision-input"][data-channel="${channel}"]`,
        ),
      ).toHaveAttribute("data-availability", "present");
    }
    await expect(second.getByTestId("history-supersedes")).toHaveText(
      "Supersedes version 1",
    );
    // Version 1 stays in the history, as it was.
    await expect(
      historyRow(page, "2026-10", 1).getByTestId("decision-input"),
    ).toHaveCount(1);
  });

  test("under a policy that needs two channels a call waits for another channel, and the customer's email decides the window over both", async ({
    page,
  }) => {
    // Two communications that each wait for the worker, and a policy version.
    test.slow();
    const stamp = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
    const product = `wait-${stamp}`;
    const campaign = `Two channels ${stamp}`;
    const name = `E2E waiting ${stamp}`;
    const email = `e2e-waiting-${stamp}@example.com`;
    // Both in September 2026, in the past: a future event time is refused, and
    // "today" can cross into another month. The cutoff runs from receipt.
    const callTime = "2026-09-15T10:00:00Z";
    const emailTime = "2026-09-16T09:30:00Z";

    await login(page, "/products");
    const productForm = shown(page, "product-form");
    await productForm.getByLabel(/^code/i).fill(product);
    await productForm.getByLabel(/^name/i).fill(`Waiting product ${stamp}`);
    await productForm.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);

    // 1. A monthly campaign whose policy waits for two channels, at most an hour.
    const campaignForm = shown(page, "campaign-form");
    await campaignForm.getByLabel(/campaign name/i).fill(campaign);
    await campaignForm.getByLabel(/window/i).selectOption("monthly");
    await campaignForm.getByRole("button", { name: /add campaign/i }).click();
    await shown(page, "campaigns-table")
      .getByRole("link", { name: campaign })
      .click();
    await expect(page).toHaveURL(/\/campaigns\/[0-9a-f-]{36}$/);
    await expect(shown(page, "campaign-window")).toHaveText("Monthly");
    const campaignId = new URL(page.url()).pathname.split("/").pop() ?? "";

    const policyForm = shown(page, "policy-form");
    await expect(policyForm.getByTestId("policy-readiness")).toContainText(
      "An opt-out never waits",
    );
    await policyForm.getByLabel("Channels needed before deciding").fill("2");
    await policyForm.getByLabel("Decide anyway after (hours)").fill("1");
    await policyForm.getByLabel("Note", { exact: true }).fill(`waits ${stamp}`);
    await policyForm
      .getByRole("button", { name: /save as new version/i })
      .click();
    // Newest first: version 2 waits.
    await expect(
      shown(page, "policies-table").getByTestId("policy-fusion").first(),
    ).toContainText("waits for 2 channels, at most 1 h");

    // 2. A call of September: scored, but its window waits for another channel.
    const call = await submitCommunication(page, {
      campaign_id: campaignId,
      channel: "call",
      event_time: callTime,
      text: [
        "Agent: Hello, this is about our savings plan. Shall I send you the details?",
        `Customer: Yes, I'm interested, please send them. (${stamp})`,
      ].join("\n"),
      customer: { full_name: name, email },
    });
    await page.goto(`/communications/${call.id}`);
    const waiting = shown(page, "waiting-line");
    await expect(waiting.getByTestId("waiting-until")).toContainText(
      /^Waiting for another channel until \d{1,2} \w{3} \d{4}, \d{2}:\d{2} UTC$/,
      { timeout: 20_000 },
    );
    await expect(waiting.getByTestId("waiting-note")).toContainText(
      "September 2026",
    );
    await expect(waiting.getByTestId("waiting-note")).toContainText(
      "At the cutoff it decides with what it has",
    );
    await expect(shown(page, "no-decision")).toHaveText(
      "No decision yet: its window waits.",
    );
    // The heading says so too: the call is scored, not scoring.
    await expect(headerPill(page, name)).toHaveText(
      "Waiting for another channel",
    );

    // The customer's campaign status card says the pair awaits a decision, until when.
    await page.goto(`/customers/${call.mid}`);
    const pair = shown(page, "campaign-status-table")
      .getByRole("row")
      .filter({ hasText: campaign });
    await expect(pair.getByTestId("status-pill")).toHaveAttribute(
      "data-status",
      "awaiting_decision",
    );
    await expect(pair.getByTestId("waiting-until")).toContainText(
      "Waiting for another channel until",
    );

    // 3. The customer's email of the same month: the second channel, so
    //    September's version 1 decides over both, and nothing waits.
    const reply = await submitCommunication(page, {
      campaign_id: campaignId,
      channel: "email",
      event_time: emailTime,
      text: `Yes, I'm very interested. Please sign me up and send me the forms. (${stamp})`,
      customer: { mid: call.mid },
    });
    expect(reply.mid).toBe(call.mid);
    await page.goto(`/communications/${reply.id}`);
    await expect(shown(page, "decision-version")).toHaveText(
      "v1 · September 2026",
      { timeout: 20_000 },
    );
    const first = historyRow(page, "2026-09", 1);
    await expect(first.getByTestId("decision-input")).toHaveCount(2);
    for (const channel of ["call", "email"]) {
      await expect(
        first.locator(
          `[data-testid="decision-input"][data-channel="${channel}"]`,
        ),
      ).toHaveAttribute("data-availability", "present");
    }
    await expect(shown(page, "waiting-line")).toHaveCount(0);
    await page.goto(`/communications/${call.id}`);
    await expect(shown(page, "decision-version")).toHaveText(
      "v1 · September 2026",
      { timeout: 20_000 },
    );
    await expect(shown(page, "waiting-line")).toHaveCount(0);

    // 4. Recompute asks first; the same policy over the same scores changes nothing.
    await historyRow(page, "2026-09", 1)
      .getByRole("button", { name: "Recompute version 1, September 2026" })
      .click();
    const dialog = shown(page, "recompute-dialog");
    await expect(dialog).toContainText("scores nothing again");
    await dialog
      .getByRole("button", { name: "Recompute", exact: true })
      .click();
    await expect(dialog.getByTestId("recompute-notice")).toContainText(
      "Nothing changed",
    );
    // News, not a failure.
    await expect(dialog.getByTestId("recompute-notice")).toHaveAttribute(
      "data-tone",
      "info",
    );
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(historyRow(page, "2026-09", 2)).toHaveCount(0);

    await page.goto(`/customers/${call.mid}`);
    const decided = shown(page, "campaign-status-table")
      .getByRole("row")
      .filter({ hasText: campaign });
    // Decided: whatever the two channels say, the pair awaits nothing now.
    await expect(decided.getByTestId("status-pill")).not.toHaveAttribute(
      "data-status",
      "awaiting_decision",
    );
    await expect(decided.getByTestId("waiting-line")).toHaveCount(0);
  });
});
