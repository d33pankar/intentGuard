/*
 * Case annotation (slice 4.9), the second journey: the owner creates an empty
 * case task and adds a monthly campaign's September case (a call and an
 * email) from the email's decision. Having seen the decision, the owner is
 * never offered the case; the reviewer and a third person, invited for the
 * run through Mailpit, each label it blind, Interested, and the task shows
 * it agreed. The month is fixed and past,
 * and the product, campaign, task and customer carry the run's tag.
 *
 * Annotation and dataset versions (ADR-0029, slice 4.1): the owner creates a
 * task over three calls uploaded in the run; the owner and the reviewer each
 * label all three, blind, and disagree on one; the task shows two in three
 * agreed; the owner settles the dispute, closes the task, previews the cut
 * (ADR-0031: a version holds an item in each of its three splits, so a seed
 * whose preview meets no refusal is chosen) and cuts a dataset version, whose
 * page shows three items and a checksum.
 *
 * An example enters a version only with training consent or a synthetic
 * origin, snapshotted from the organization when it is written. The shared
 * `lab` organization holds invented data only (these journeys' and the demo's,
 * which marks it synthetic too), so the journey marks it synthetic in
 * Settings → Organization before anyone annotates, and leaves it so.
 *
 * The task is narrowed to the run's own product's campaign and to
 * communications in no other task: earlier runs leave calls and tasks in the
 * organization. Customers are told apart by email, so no phone prefix is
 * shared with the other journeys, and the calls' words carry the run's stamp,
 * so no text copies another run's or a line of the baseline's corpus.
 */
import { expect, type Locator, type Page, test } from "@playwright/test";

const owner = {
  email: process.env.E2E_EMAIL ?? "e2e@intentguard.local",
  password: process.env.E2E_PASSWORD ?? "e2e-password-change-me",
};
const reviewer = {
  email: process.env.E2E_REVIEWER_EMAIL ?? "e2e-reviewer@intentguard.local",
  password: process.env.E2E_REVIEWER_PASSWORD ?? "e2e-reviewer-password-1",
};

type Account = typeof owner;

/** How many seeds the cut is previewed with before one deals an item to each split. */
const MAX_SEEDS = 12;

async function login(page: Page, next: string, account: Account) {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  await page.getByLabel(/email/i).fill(account.email);
  await page.getByLabel(/password/i).fill(account.password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(new RegExp(`${next.replace(/\//g, "\\/")}$`));
}

/**
 * The shown copy of an element. Next keeps a page it left recently in the
 * document, hidden, which a test id or a label would find too.
 */
function shown(page: Page, testId: string): Locator {
  return page.getByTestId(testId).filter({ visible: true });
}

/** Follows a sidebar link: a client-side navigation, so the page is interactive at once. */
async function openFromSidebar(page: Page, name: string, path: RegExp) {
  await page.getByRole("link", { name, exact: true }).first().click();
  await expect(page).toHaveURL(path);
}

/**
 * Marks the organization's data synthetic in Settings → Organization, unless
 * it is already: examples written from now on may enter a dataset version.
 */
async function markDataSynthetic(page: Page) {
  await openFromSidebar(page, "Organization", /\/settings\/organization$/);
  const settings = shown(page, "review-settings-form");
  const origin = settings.getByLabel("Data origin");
  if ((await origin.inputValue()) === "synthetic") {
    return;
  }
  await origin.selectOption("synthetic");
  await settings.getByRole("button", { name: "Save review settings" }).click();
  await expect(settings.getByText("Saved.")).toBeVisible();
}

interface Call {
  product: string;
  name: string;
  email: string;
  /** The customer's only turn. */
  customerSays: string;
}

/**
 * Uploads a call on "Score a communication", reached through the sidebar (a full load
 * followed at once by the upload can hand the file to the input before the
 * form has hydrated), and waits for its page. Scoring is not waited for:
 * annotators never see it.
 */
async function uploadCall(page: Page, call: Call) {
  await openFromSidebar(
    page,
    "Score a communication",
    /\/communications\/new$/,
  );
  const today = new Date().toISOString().slice(0, 10);
  const transcript = [
    `Customer Name: ${call.name}`,
    `Date of Call: ${today}`,
    "---",
    "Agent: Hello, this is about our savings plan. Shall I send you the details?",
    `Customer: ${call.customerSays}`,
  ].join("\n");
  const form = shown(page, "ingest-form");
  await form.getByLabel(/transcript file/i).setInputFiles({
    name: "call.txt",
    mimeType: "text/plain",
    buffer: Buffer.from(transcript, "utf-8"),
  });
  await expect(shown(page, "extract-preview")).toContainText(
    `Customer name: ${call.name}`,
  );
  await form.getByLabel(/^product/i).selectOption(call.product);
  // Always set, never left over from a recently visited form.
  await form.getByLabel(/^customer name/i).fill(call.name);
  await form.getByLabel(/^phone/i).fill("");
  await form.getByLabel(/^customer email/i).fill(call.email);
  await form.getByRole("button", { name: /score the communication/i }).click();
  await expect(page).toHaveURL(/\/communications\/[0-9a-f-]{36}$/, {
    timeout: 20_000,
  });
  await expect(
    shown(page, "communication-title").filter({ hasText: call.name }),
  ).toBeVisible();
}

interface Choice {
  /** The key that picks the label. */
  key: "1" | "2" | "3";
  /** The label's radio button. */
  name: "Interested" | "Uncertain" | "Disengaged";
}

/**
 * Labels every item the annotate page offers, one at a time, with the label
 * `choose` picks for its text, by its key, until nothing is left. The keys
 * work once the form has mounted, so a press is repeated until its radio
 * button is checked.
 */
async function annotateEach(
  page: Page,
  count: number,
  choose: (text: string) => Choice,
) {
  const card = shown(page, "annotation-text-card");
  const form = shown(page, "annotate-form");
  const done = shown(page, "annotate-done");
  for (let read = 0; read < count; read += 1) {
    const position = card.getByTestId("annotation-position");
    await expect(position).toHaveText(new RegExp(` of ${count}$`));
    const current = (await position.textContent()) ?? "";
    const choice = choose(
      (await card.getByTestId("annotation-text").textContent()) ?? "",
    );
    const radio = form.getByRole("radio", { name: choice.name });
    await expect(async () => {
      await page.keyboard.press(choice.key);
      await expect(radio).toBeChecked({ timeout: 1_000 });
    }).toPass();
    await form.getByRole("button", { name: "Save and next" }).click();
    // The next item replaces this one, or nothing is left.
    await expect(
      done.or(position.filter({ hasNotText: current })),
    ).toBeVisible();
  }
  await expect(done).toContainText("Nothing left for you.");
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

/** Where the stack's Mailpit answers (the invitation emails land there). */
const MAILPIT_URL = process.env.E2E_MAILPIT_URL ?? "http://localhost:8025";

/** The session's CSRF token, which every session write sends. */
async function csrfToken(page: Page): Promise<string> {
  const csrf = await page.request.get("/api/v1/csrf");
  expect(csrf.ok(), `GET /api/v1/csrf answered ${csrf.status()}`).toBe(true);
  return (await csrf.json()).data.csrf_token;
}

/**
 * Invites `email` into the owner's organization with `role`, and reads the
 * invitation's token from its email in Mailpit (the token is shown once,
 * in the email's link, never in an API answer).
 */
async function inviteMember(
  page: Page,
  email: string,
  role: string,
): Promise<string> {
  const invited = await page.request.post("/api/v1/orgs/current/invitations", {
    headers: { "X-CSRFToken": await csrfToken(page) },
    data: { email, role },
  });
  expect(
    invited.status(),
    `POST /api/v1/orgs/current/invitations answered ${invited.status()}`,
  ).toBe(201);
  let token: string | null = null;
  await expect
    .poll(
      async () => {
        const search = await page.request.get(
          `${MAILPIT_URL}/api/v1/search?query=${encodeURIComponent(`to:"${email}"`)}`,
        );
        if (!search.ok()) {
          return null;
        }
        const id: string | undefined = (await search.json()).messages?.[0]?.ID;
        if (!id) {
          return null;
        }
        const message = await page.request.get(
          `${MAILPIT_URL}/api/v1/message/${id}`,
        );
        const text: string = (await message.json()).Text ?? "";
        token = /signup\?token=([A-Za-z0-9_-]+)/.exec(text)?.[1] ?? null;
        return token;
      },
      { timeout: 20_000, message: `the invitation email to ${email}` },
    )
    .not.toBeNull();
  return token ?? "";
}

/** Accepts an invitation as a new person: the browser is signed in, in the organization. */
async function acceptInvitation(page: Page, token: string, name: string) {
  await page.goto("/login");
  const accepted = await page.request.post("/api/v1/invitations/accept", {
    headers: { "X-CSRFToken": await csrfToken(page) },
    data: {
      token,
      password: `e2e-${token.slice(0, 12)}-Pw1`,
      display_name: name,
    },
  });
  expect(
    accepted.ok(),
    `POST /api/v1/invitations/accept answered ${accepted.status()}`,
  ).toBe(true);
}

/**
 * Labels the one case the annotate page offers, by its key, and saves it:
 * the page then says nothing is left. The texts are read first, in the
 * order shown, and must be the call before the email.
 */
async function annotateCase(page: Page, choice: Choice, words: string[]) {
  const card = shown(page, "annotation-case-card");
  await expect(card.getByTestId("annotation-position")).toHaveText(
    "Case, the task's only one",
  );
  await expect(card.getByTestId("case-window")).toContainText("September 2026");
  const texts = card.getByTestId("case-text");
  await expect(texts).toHaveCount(words.length);
  for (const [index, said] of words.entries()) {
    await expect(texts.nth(index).getByTestId("case-text-words")).toContainText(
      said,
    );
  }
  await expect(texts.nth(0)).toHaveAttribute("data-channel", "call");
  await expect(texts.nth(1)).toHaveAttribute("data-channel", "email");
  // Blind (ADR-0029): no customer, score or model output on the page.
  const panel = shown(page, "annotate-panel");
  await expect(panel).not.toContainText(/MID-\d/);
  await expect(panel).not.toContainText(/score|assessment|fused/i);
  await expect(shown(page, "case-rule-note")).toContainText(
    "Label the case, not each text",
  );
  const form = shown(page, "annotate-form");
  const radio = form.getByRole("radio", { name: choice.name });
  await expect(async () => {
    await page.keyboard.press(choice.key);
    await expect(radio).toBeChecked({ timeout: 1_000 });
  }).toPass();
  await form.getByRole("button", { name: "Save and next" }).click();
  await expect(shown(page, "annotate-done")).toContainText(
    "Nothing left for you.",
  );
}

test.describe("annotation journey", () => {
  test("two people label three calls blind and disagree on one; the owner settles it, closes the task, previews and cuts a version", async ({
    page,
    browser,
  }) => {
    // Two people, three uploads, eight readings, previews and a version.
    test.slow();
    const stamp = Date.now().toString(36);
    const tag = `${stamp}${Math.floor(Math.random() * 1e6).toString(36)}`;
    const product = `annotate-${stamp}`;
    const productName = `Annotation product ${stamp}`;
    const taskName = `E2E annotation ${stamp}`;
    const keen = `Count me in for the ${tag} card: post the application form to my office and I will return it signed by Friday.`;
    const unsure = `Maybe after the festival season; the ${tag} card fee worries me, so write to me again in a few months.`;
    const cold = `No, the ${tag} card is not for me and I will not change my mind about any offer of yours, thank you.`;
    const isKeen = (text: string) => text.includes(keen);
    const isCold = (text: string) => text.includes(cold);

    // 1. The owner marks the organization's data synthetic, creates a product
    //    and uploads three calls for it: its default campaign holds exactly these.
    await login(page, "/products", owner);
    await markDataSynthetic(page);
    await openFromSidebar(page, "Products", /\/products$/);
    const productForm = shown(page, "product-form");
    await productForm.getByLabel(/^code/i).fill(product);
    await productForm.getByLabel(/^name/i).fill(productName);
    await productForm.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);
    await uploadCall(page, {
      product,
      name: `E2E keen ${stamp}`,
      email: `e2e-annotation-keen-${tag}@example.com`,
      customerSays: keen,
    });
    await uploadCall(page, {
      product,
      name: `E2E unsure ${stamp}`,
      email: `e2e-annotation-unsure-${tag}@example.com`,
      customerSays: unsure,
    });
    await uploadCall(page, {
      product,
      name: `E2E cold ${stamp}`,
      email: `e2e-annotation-cold-${tag}@example.com`,
      customerSays: cold,
    });

    // 2. The owner creates a task over the product's campaign, in no other task.
    await openFromSidebar(page, "Datasets", /\/datasets$/);
    await page.getByRole("button", { name: "New task" }).click();
    const newTask = shown(page, "new-task-dialog");
    await newTask.getByLabel("Name", { exact: true }).fill(taskName);
    await newTask
      .getByLabel("Instructions (optional)")
      .fill("Read the customer's words alone: is the customer interested?");
    await newTask
      .getByLabel("Campaign", { exact: true })
      .selectOption({ label: `${productName} · Default` });
    await expect(
      newTask.getByRole("checkbox", { name: "In no other task" }),
    ).toBeChecked();
    await newTask.getByLabel("Sample size", { exact: true }).fill("3");
    await newTask.getByRole("button", { name: "Create task" }).click();
    await expect(page).toHaveURL(/\/datasets\/tasks\/[0-9a-f-]{36}$/);
    const taskPath = new URL(page.url()).pathname;
    await expect(shown(page, "task-title")).toHaveText(taskName);
    await expect(shown(page, "task-sample")).toContainText(
      "3 drawn of 3 matching",
    );
    await expect(shown(page, "progress-open")).toHaveText("3");

    // 3. The owner reads all three: the keen call is interested, the cold one
    //    disengaged, the other uncertain.
    await page.getByRole("link", { name: "Annotate", exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`${taskPath}/annotate$`));
    await expect(shown(page, "annotate-instructions")).toContainText(
      "Read the customer's words alone",
    );
    await annotateEach(page, 3, (text) =>
      isKeen(text)
        ? { key: "1", name: "Interested" }
        : isCold(text)
          ? { key: "3", name: "Disengaged" }
          : { key: "2", name: "Uncertain" },
    );

    const reviewerContext = await browser.newContext();
    try {
      // 4. The reviewer finds the task and reads all three, blind: the keen
      //    call is interested too, the other two disengaged.
      const reviewerPage = await reviewerContext.newPage();
      await login(reviewerPage, "/datasets", reviewer);
      const row = shown(reviewerPage, "task-row").filter({
        hasText: taskName,
      });
      await expect(row).toHaveCount(1);
      await row.getByRole("link", { name: "Annotate" }).click();
      await expect(reviewerPage).toHaveURL(new RegExp(`${taskPath}/annotate$`));
      await annotateEach(reviewerPage, 3, (text) =>
        isKeen(text)
          ? { key: "1", name: "Interested" }
          : { key: "3", name: "Disengaged" },
      );
      // A reviewer reads the task's progress, but neither its figures nor its disputes.
      await reviewerPage.goto(taskPath);
      await expect(shown(reviewerPage, "progress-disputed")).toHaveText("1");
      await expect(shown(reviewerPage, "agreement-card")).toHaveCount(0);
    } finally {
      await reviewerContext.close();
    }

    // 5. The task shows two in three agreed over its three items.
    await page.goto(taskPath);
    await expect(shown(page, "progress-agreed")).toHaveText("2");
    await expect(shown(page, "progress-disputed")).toHaveText("1");
    await expect(shown(page, "agreement-raw-value")).toHaveText(/^66\.7%|^67%/);
    await expect(shown(page, "agreement-raw-n")).toHaveText("n = 3");

    // 6. The owner settles the dispute: both readings side by side, then the final label.
    const disputed = shown(page, "disputed-item-row");
    await expect(disputed).toHaveCount(1);
    await disputed.getByRole("link", { name: "Adjudicate" }).click();
    await expect(page).toHaveURL(
      new RegExp(`${taskPath}/items/[0-9a-f-]{36}$`),
    );
    await expect(shown(page, "annotation-text")).toContainText(unsure);
    const readings = shown(page, "reading");
    await expect(readings).toHaveCount(2);
    await expect(readings.getByTestId("reading-label")).toHaveText([
      "Uncertain",
      "Disengaged",
    ]);
    const settle = shown(page, "adjudication-form");
    await settle.getByRole("radio", { name: "Uncertain" }).check();
    await settle.getByLabel("Scenario (optional)").selectOption("not_now");
    await settle.getByRole("button", { name: "Record final label" }).click();
    await expect(
      shown(page, "adjudication-result").getByTestId("reading-label"),
    ).toHaveText("Uncertain");
    await expect(shown(page, "item-state")).toHaveText("Adjudicated");

    // 7. The owner closes the task.
    await page.getByRole("link", { name: "Back to the task" }).click();
    await expect(page).toHaveURL(new RegExp(`${taskPath}$`));
    await expect(shown(page, "disputed-items-empty")).toBeVisible();
    await page.getByRole("button", { name: "Close task" }).click();
    const close = shown(page, "close-task-dialog");
    await close.getByRole("button", { name: "Close the task" }).click();
    await expect(close).toBeHidden();
    await expect(shown(page, "task-status")).toHaveText("Closed");

    // 8. The owner previews a cut into a new dataset, choosing the first seed
    //    whose preview puts an item in each split, then cuts it; its page
    //    shows the three items and a checksum.
    await page.getByRole("button", { name: "Create dataset version" }).click();
    const cut = shown(page, "version-dialog");
    // A new dataset per run: its first version holds this task's items only.
    await cut.getByLabel("Dataset", { exact: true }).selectOption("new");
    await cut.getByLabel("New dataset name").fill(`e2e-${stamp}`);
    await expect(
      cut.getByRole("checkbox", { name: `${taskName} (this task)` }),
    ).toBeChecked();
    const create = cut.getByRole("button", { name: "Create version" });
    await expect(create).toBeDisabled();
    const preview = cut.getByTestId("version-preview");
    for (let seed = 0; seed < MAX_SEEDS; seed += 1) {
      await cut.getByLabel("Seed").fill(String(seed));
      await cut.getByRole("button", { name: "Preview cut" }).click();
      await expect(preview).toBeVisible({ timeout: 20_000 });
      if ((await preview.getAttribute("data-refused")) === null) {
        break;
      }
      await expect(preview).toHaveAttribute(
        "data-refused",
        "dataset_split_empty",
      );
    }
    await expect(preview).not.toHaveAttribute("data-refused");
    await expect(preview.getByTestId("preview-summary")).toHaveText(
      "This cut would write 3 items. No version is written until you create it.",
    );
    await expect(preview.getByTestId("leakage-passed")).toHaveText(
      "Every check passed.",
    );
    await create.click();
    await expect(page).toHaveURL(/\/datasets\/versions\/[0-9a-f-]{36}$/, {
      timeout: 20_000,
    });
    await expect(shown(page, "version-title")).toHaveText(`e2e-${stamp} v1`);
    await expect(shown(page, "version-items")).toHaveText("3 items");
    await expect(shown(page, "content-sha256")).toHaveText(/^[0-9a-f]{64}$/);
    await expect(shown(page, "leakage-passed")).toHaveText(
      "Every check passed.",
    );
    await expect(shown(page, "version-provisional")).toHaveCount(0);
  });
  test("a case task takes a monthly campaign's decision as a case from its owner, and two other people label it blind and agree", async ({
    page,
    browser,
  }) => {
    // Two communications scored, two people, one case.
    test.slow();
    const stamp = Date.now().toString(36);
    const tag = `${stamp}${Math.floor(Math.random() * 1e6).toString(36)}`;
    const product = `cases-${tag}`;
    const productName = `Case product ${tag}`;
    const campaignName = `Monthly cases ${tag}`;
    const taskName = `E2E cases ${tag}`;
    // A fixed past month: a future event time is refused, and today can cross months.
    const callTime = "2026-09-10T10:00:00Z";
    const emailTime = "2026-09-12T09:30:00Z";
    const callWords = `Yes, sign me up for the ${tag} card and call me on Tuesday at three.`;
    const emailWords = `Confirming by email: please go ahead with the ${tag} card application.`;

    // 1. The owner creates a product and a monthly campaign for it.
    await login(page, "/products", owner);
    const productForm = shown(page, "product-form");
    await productForm.getByLabel(/^code/i).fill(product);
    await productForm.getByLabel(/^name/i).fill(productName);
    await productForm.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);
    const campaignForm = shown(page, "campaign-form");
    await campaignForm.getByLabel(/campaign name/i).fill(campaignName);
    await campaignForm.getByLabel(/window/i).selectOption("monthly");
    await campaignForm.getByRole("button", { name: /add campaign/i }).click();
    await shown(page, "campaigns-table")
      .getByRole("link", { name: campaignName })
      .click();
    await expect(page).toHaveURL(/\/campaigns\/[0-9a-f-]{36}$/);
    const campaignId = new URL(page.url()).pathname.split("/").pop() ?? "";

    // 2. A call and an email of September: September's decision fuses both.
    const call = await submitCommunication(page, {
      campaign_id: campaignId,
      channel: "call",
      event_time: callTime,
      text: [
        "Agent: Hello, this is about our card. Shall I send you the forms?",
        `Customer: ${callWords}`,
      ].join("\n"),
      customer: {
        full_name: `E2E case ${tag}`,
        email: `e2e-case-${tag}@example.com`,
      },
    });
    const email = await submitCommunication(page, {
      campaign_id: campaignId,
      channel: "email",
      event_time: emailTime,
      text: emailWords,
      customer: { mid: call.mid },
    });
    expect(email.mid).toBe(call.mid);

    // 3. The owner creates an empty case task.
    await openFromSidebar(page, "Datasets", /\/datasets$/);
    await page.getByRole("button", { name: "New task" }).click();
    const newTask = shown(page, "new-task-dialog");
    await newTask.getByLabel("Name", { exact: true }).fill(taskName);
    await newTask.getByLabel("Items", { exact: true }).selectOption("case");
    await expect(newTask.getByLabel("Sample size")).toHaveCount(0);
    await newTask.getByRole("button", { name: "Create task" }).click();
    await expect(page).toHaveURL(/\/datasets\/tasks\/[0-9a-f-]{36}$/);
    const taskPath = new URL(page.url()).pathname;
    await expect(shown(page, "task-title")).toHaveText(taskName);
    await expect(shown(page, "case-items-empty")).toBeVisible();

    // 4. From the email's page, the owner adds September's case to the task.
    await page.goto(`/communications/${email.id}`);
    await expect(shown(page, "decision-version")).toHaveText(
      /^v\d+ · September 2026$/,
      { timeout: 20_000 },
    );
    await shown(page, "decision-card")
      .getByRole("button", { name: "Add to a case task" })
      .click();
    const add = shown(page, "add-case-dialog");
    await add
      .getByLabel("Case task")
      .selectOption({ label: `${taskName} (0 cases)` });
    await add.getByRole("button", { name: "Add the case" }).click();
    await expect(add.getByTestId("add-case-added")).toContainText(
      `Added to ${taskName}`,
    );
    await add.getByRole("button", { name: "Done" }).click();
    await expect(add).toBeHidden();

    // 5. The task holds the case, by its window alone.
    await page.goto(taskPath);
    const row = shown(page, "case-item-row");
    await expect(row).toHaveCount(1);
    await expect(row.getByTestId("case-item-window")).toHaveText(
      "September 2026",
    );
    await expect(row).not.toContainText(call.mid);

    // 6. The owner added the case from its decision, so another person
    //    labels it: the annotate page never offers it to the owner.
    await page.getByRole("link", { name: "Annotate", exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`${taskPath}/annotate$`));
    await expect(shown(page, "annotate-done")).toContainText(
      "Nothing left for you.",
    );
    await expect(shown(page, "annotation-case-card")).toHaveCount(0);

    // 7. The reviewer finds the task and labels the case blind, Interested.
    const reviewerContext = await browser.newContext();
    try {
      const reviewerPage = await reviewerContext.newPage();
      await login(reviewerPage, "/datasets", reviewer);
      const taskRow = shown(reviewerPage, "task-row").filter({
        hasText: taskName,
      });
      await expect(taskRow).toHaveCount(1);
      await taskRow.getByRole("link", { name: "Annotate" }).click();
      await expect(reviewerPage).toHaveURL(new RegExp(`${taskPath}/annotate$`));
      await annotateCase(reviewerPage, { key: "1", name: "Interested" }, [
        callWords,
        emailWords,
      ]);
    } finally {
      await reviewerContext.close();
    }

    // 8. A third person, invited for this run, labels it blind, Interested too.
    const annotatorEmail = `e2e-annotator-${tag}@example.com`;
    const invitation = await inviteMember(page, annotatorEmail, "reviewer");
    const annotatorContext = await browser.newContext();
    try {
      const annotatorPage = await annotatorContext.newPage();
      await acceptInvitation(annotatorPage, invitation, `E2E annotator ${tag}`);
      await annotatorPage.goto(`${taskPath}/annotate`);
      await annotateCase(annotatorPage, { key: "1", name: "Interested" }, [
        callWords,
        emailWords,
      ]);
    } finally {
      await annotatorContext.close();
    }

    // 9. The case is agreed: two equal labels, nothing to settle.
    await page.goto(taskPath);
    await expect(shown(page, "progress-agreed")).toHaveText("1");
    await expect(shown(page, "progress-open")).toHaveText("0");
    await expect(shown(page, "agreement-raw-value")).toHaveText(/^100(\.0)?%$/);
    await expect(shown(page, "agreement-raw-n")).toHaveText("n = 1");
    await expect(
      shown(page, "case-item-row").getByTestId("item-state"),
    ).toHaveText("Agreed");
    await expect(shown(page, "disputed-items-empty")).toBeVisible();
  });
});
