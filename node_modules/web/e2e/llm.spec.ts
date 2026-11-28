/*
 * The LLM scorer (ADR-0036, slice 4.10), against the e2e stub only
 * (`infra/compose.e2e.yaml`: `llm-stub` at http://llm-stub:8090, the one
 * host the stack's allowlist names; `just up-e2e`). No real provider is
 * ever called.
 *
 * The owner adds a credential (the secret is write-only: the field empties
 * and the list shows its prefix alone) and tests it; adds one the stub
 * refuses (`stub-reject`), sees the test say so, and revokes it after
 * asking. The owner grants consent to the stub's host under the API's
 * statement by typing the organization's slug, creates an LLM scorer from
 * the credential, and shadows it on a campaign of the run's own. A call is
 * scored; the LLM's rationale shows on the Shadow card, grounded. The owner
 * revokes consent; the next call's LLM shadow is refused before anything
 * is sent.
 *
 * A refused call leaves nothing behind (no call row, no shadow row, no
 * retry), so the journey waits on the `llm` queue's own work: a third call,
 * an opt-out, has its LLM shadow job queued after the refused one on the
 * same queue, and it needs no consent, because a guard decides it and
 * nothing is sent; its row shows the opt-out rule. The `llm-worker` fetches
 * that queue oldest first, one job at a time in the journeys
 * (`infra/compose.e2e.yaml`), so by then the refused job has run. The second
 * call has no LLM row, and the credential's calls today have not moved:
 * neither the refusal nor the opt-out made a request.
 *
 * Slice 4.11 adds two things to the same journey. The credential form offers
 * Anthropic and Google: choosing one fills in its endpoint, which stays
 * editable, and asks for a key (checked in the browser, nothing is sent). And
 * the model's Comparison tab scores a past period: two calls are scored
 * before anything shadows the campaign, so they have no row of the LLM
 * scorer; its estimate counts them (2 calls, up to 2 requests, the cap left, the
 * owner's consent), a confirmation says what starting does, the backfill
 * runs in `jobs` mode on the `llm` queue (the stub's batch mode waits for a
 * five-minute poll, so a provider batch is left to the unit and API tests)
 * and completes, and its rows read on the comparison (3 of 3 calls shadowed)
 * and on a call's Shadow card. It runs before consent is revoked: the
 * journey is one test because consent is shared by the organization and the
 * host, so a second spec running beside it would see it revoked.
 *
 * Consent is per organization and host, so the run tidies first: a consent
 * an earlier run left standing is revoked, then granted again (one given to
 * an earlier statement asks for consent again anyway). Every label, name,
 * product and customer is the run's own.
 */
import { expect, type Locator, type Page, test } from "@playwright/test";

const email = process.env.E2E_EMAIL ?? "e2e@intentguard.local";
const password = process.env.E2E_PASSWORD ?? "e2e-password-change-me";
const slug = process.env.E2E_ORG_SLUG ?? "lab";

/** The stub as the stack's allowlist names it. */
const STUB_URL = "http://llm-stub:8090/v1";
const STUB_HOST = "llm-stub:8090";
const STUB_MODEL = "stub-model";
/** The secret the stub answers with a 401. */
const REJECTED = "stub-reject";

/** How long a scored call's page may take: the redirect, then the deciding assessment. */
const SCORE_TIMEOUT = 20_000 + 30_000;
/** How long a call's shadow row may take: the shadow worker runs at the lowest priority. */
const SHADOW_TIMEOUT = 90_000;
/** How long a backfill of two calls may take: its jobs run at priority 1, behind everything live. */
const BACKFILL_TIMEOUT = 150_000;

async function login(page: Page, next: string) {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  await page.getByLabel(/email/i).fill(email);
  await page.getByLabel(/password/i).fill(password);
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
 * Opens Settings, LLM providers through the settings tabs, once both lists
 * are read. Every journey reads as the same member, so while others poll
 * the read throttle may answer 429 for a while: the page is read again.
 */
async function openProviders(page: Page) {
  await openFromSidebar(page, "Organization", /\/settings\/organization$/);
  await page
    .getByRole("navigation", { name: "Settings" })
    .getByRole("link", { name: "LLM providers" })
    .click();
  await expect(page).toHaveURL(/\/settings\/llm-providers$/);
  await expect(shown(page, "llm-credential-form")).toBeVisible();
  const throttled = page
    .getByText("Too many requests")
    .filter({ visible: true });
  const listed = shown(page, "llm-credential-row")
    .first()
    .or(shown(page, "llm-credentials-empty"));
  await expect(async () => {
    if ((await throttled.count()) > 0) {
      await page.reload();
    }
    await expect(throttled).toHaveCount(0, { timeout: 5_000 });
    await expect(listed).toBeVisible({ timeout: 5_000 });
  }).toPass({ timeout: 75_000, intervals: [5_000, 15_000] });
}

/**
 * Opens the model's Comparison tab, once the past-period card has read its
 * campaigns and its (empty) list of backfills. Every journey reads as the same
 * member, so while others poll the read throttle may answer 429 for a while (a
 * failed read says "Too many requests"): the page is read again, as
 * `openProviders` does.
 */
async function openComparison(page: Page, modelPath: string) {
  await page.goto(`${modelPath}?tab=comparison`);
  const throttled = page
    .getByText("Too many requests")
    .filter({ visible: true });
  const card = shown(page, "score-past-period");
  await expect(async () => {
    if ((await throttled.count()) > 0) {
      await page.reload();
    }
    await expect(throttled).toHaveCount(0, { timeout: 5_000 });
    await expect(card.getByTestId("backfill-form")).toBeVisible({
      timeout: 5_000,
    });
    await expect(card.getByTestId("backfills-empty")).toBeVisible({
      timeout: 5_000,
    });
  }).toPass({ timeout: 75_000, intervals: [5_000, 15_000] });
}

/** A credential's row in the list, by its label. */
function credentialRow(page: Page, label: string): Locator {
  return shown(page, "llm-credential-row").and(
    page.locator(`[data-label="${label}"]`),
  );
}

/** The stub host's row in the consents card. */
function consentRow(page: Page): Locator {
  return shown(page, "consent-row").and(
    page.locator(`[data-host="${STUB_HOST}"]`),
  );
}

/** Adds a credential through the form; answers its row once listed. */
async function addCredential(
  page: Page,
  { label, secret }: { label: string; secret: string },
): Promise<Locator> {
  const form = shown(page, "llm-credential-form");
  await form.getByLabel("Label").fill(label);
  await form.getByLabel("Base URL").fill(STUB_URL);
  await form.getByLabel("Model id").fill(STUB_MODEL);
  const field = form.getByLabel("Secret");
  await field.fill(secret);
  await form.getByRole("button", { name: "Add credential" }).click();
  await expect(shown(page, "llm-credential-added")).toContainText(
    `Added ${label}.`,
  );
  // The form is cleared, and the secret is never shown again.
  await expect(field).toHaveValue("");
  await expect(form.getByLabel("Label")).toHaveValue("");
  const row = credentialRow(page, label);
  await expect(row).toHaveCount(1);
  await expect(row.getByTestId("llm-credential-status")).toHaveText("Active");
  await expect(row.getByTestId("llm-host")).toContainText(STUB_HOST);
  await expect(page.locator("body")).not.toContainText(secret);
  return row;
}

/** Today's calls of a credential, as its row counts them. */
async function callsToday(row: Locator): Promise<number> {
  const text =
    (await row.getByTestId("llm-credential-usage").textContent()) ?? "";
  const match = /^([\d,]+) of /.exec(text);
  expect(match, `a usage line in "${text}"`).toBeTruthy();
  return Number((match?.[1] ?? "0").replaceAll(",", ""));
}

/** Opens the stub host's consent dialog from its row. */
async function openConsent(page: Page, action: "Grant" | "Review") {
  await consentRow(page)
    .getByRole("button", { name: `${action} consent for ${STUB_HOST}` })
    .click();
  const dialog = page.getByTestId("consent-dialog");
  await expect(dialog).toBeVisible();
  return dialog;
}

/** Revokes the stub host's consent from its dialog. */
async function revokeConsent(page: Page) {
  const dialog = await openConsent(page, "Review");
  await expect(dialog).toContainText(
    "Revoking consent stops calls to this host at once",
  );
  await dialog.getByRole("button", { name: "Revoke consent" }).click();
  await expect(dialog).toBeHidden();
  await expect(consentRow(page).getByTestId("consent-state")).toHaveText(
    "Revoked",
  );
}

/** A call's transcript for `customer`. */
function transcriptFor(customer: string, line: string): string {
  const today = new Date().toISOString().slice(0, 10);
  return [
    `Customer Name: ${customer}`,
    `Date of Call: ${today}`,
    "---",
    "Agent: Hello, this is about our travel card. Shall I send you the details?",
    `Customer: ${line}`,
  ].join("\n");
}

/**
 * Scores a call for the product's default campaign, naming no model, and
 * waits on its page for the deciding assessment; answers the page's path.
 */
async function scoreCall(
  page: Page,
  {
    code,
    customer,
    email: customerEmail,
    line,
  }: Record<"code" | "customer" | "email" | "line", string>,
): Promise<string> {
  await openFromSidebar(
    page,
    "Score a communication",
    /\/communications\/new$/,
  );
  const ingest = shown(page, "ingest-form");
  await ingest.getByLabel(/transcript file/i).setInputFiles({
    name: "call.txt",
    mimeType: "text/plain",
    buffer: Buffer.from(transcriptFor(customer, line), "utf-8"),
  });
  await expect(shown(page, "extract-preview")).toContainText(
    `Customer name: ${customer}`,
  );
  await ingest.getByLabel(/^product/i).selectOption(code);
  await ingest.getByLabel(/^customer name/i).fill(customer);
  await ingest.getByLabel(/^phone/i).fill("");
  await ingest.getByLabel(/^customer email/i).fill(customerEmail);
  await ingest
    .getByRole("button", { name: /score the communication/i })
    .click();
  await expect(page).toHaveURL(/\/communications\/[0-9a-f-]{36}$/, {
    timeout: 20_000,
  });
  await expect(shown(page, "assessment-model")).toBeVisible({
    timeout: SCORE_TIMEOUT - 20_000,
  });
  return new URL(page.url()).pathname;
}

/**
 * Waits for the call's shadow row by `model` on its page. The card follows
 * its rows for a while after scoring ends; behind other journeys' shadow
 * work the page is read again.
 */
async function shadowRowOf(
  page: Page,
  path: string,
  model: string,
): Promise<Locator> {
  const row = shown(page, "shadow-row").filter({ hasText: model });
  let first = true;
  await expect(async () => {
    if (!first) {
      await page.goto(path);
    }
    first = false;
    await expect(row).toHaveCount(1, { timeout: 10_000 });
  }).toPass({ timeout: SHADOW_TIMEOUT });
  return row;
}

/** Starts a model shadowing the campaign on its page, on every call. */
async function shadow(page: Page, model: string) {
  const card = shown(page, "shadow-models");
  const form = card.getByTestId("shadow-rule-form");
  const select = form.getByLabel("Model to shadow");
  const option = await select
    .locator("option")
    .filter({ hasText: `(${model})` })
    .first()
    .textContent();
  expect(option, `${model} is offered`).toBeTruthy();
  await select.selectOption({ label: option ?? "" });
  await form.getByLabel("Sample (% of calls)").fill("100");
  await form.getByRole("button", { name: "Start shadowing" }).click();
  const rule = card.getByTestId("shadow-rule-row").filter({ hasText: model });
  await expect(rule).toHaveCount(1);
  await expect(rule.getByTestId("shadow-rule-stopped")).toHaveText("Shadowing");
}

/**
 * Chooses the run's campaign in a picker: its option reads
 * "<product> · Default", and the product is the run's own.
 */
async function chooseCampaign(picker: Locator, productName: string) {
  const options = picker.locator("option").filter({ hasText: productName });
  await expect(options).toHaveCount(1);
  await picker.selectOption({ label: (await options.textContent()) ?? "" });
}

/**
 * The credential form's providers (slice 4.11), in the browser alone:
 * Anthropic and Google fill in the vendor's endpoint, which stays
 * editable, and refuse a blank key before anything is sent; going back to
 * an OpenAI-compatible endpoint clears the vendor's URL. The form is left
 * as it was found.
 */
async function checkProviderChoices(page: Page) {
  const form = shown(page, "llm-credential-form");
  const provider = form.getByLabel("Provider");
  const url = form.getByLabel("Base URL");
  await expect(provider.locator("option")).toHaveText([
    "OpenAI-compatible",
    "Anthropic",
    "Google",
  ]);
  await expect(url).toHaveValue("");

  await provider.selectOption("anthropic");
  await expect(url).toHaveValue("https://api.anthropic.com");
  await provider.selectOption("google");
  await expect(url).toHaveValue("https://generativelanguage.googleapis.com");
  await expect(form.getByTestId("llm-base-url-help")).toContainText(
    "The vendor's own API endpoint",
  );

  // A key is required: refused here, nothing sent, nothing stored.
  await form.getByLabel("Label").fill("not added");
  await form.getByLabel("Model id").fill("not-a-model");
  await form.getByRole("button", { name: "Add credential" }).click();
  await expect(form).toContainText("Google needs a key: paste its API key.");
  // No "added" notice: the form refused before anything was sent.
  await expect(shown(page, "llm-credential-added")).toHaveCount(0);

  await provider.selectOption("openai_compatible");
  await expect(url).toHaveValue("");
  await form.getByLabel("Label").fill("");
  await form.getByLabel("Model id").fill("");
}

test.describe("LLM scorer journey", () => {
  test("add a credential and consent, create an LLM scorer and shadow it, read its rationale, score a past period, then revoke consent and see the next shadow call refused", async ({
    page,
  }) => {
    // Five calls scored (two of them before anything shadows), four of them
    // read as shadow rows, a backfill, and the settings around them.
    test.setTimeout(
      5 * SCORE_TIMEOUT + 4 * SHADOW_TIMEOUT + BACKFILL_TIMEOUT + 120_000,
    );
    const stamp = Date.now().toString(36);
    const tag = `${stamp}${Math.floor(Math.random() * 1e6).toString(36)}`;
    const label = `E2E LLM ${tag}`;
    const rejected = `E2E rejected ${tag}`;
    // Invented; the stub takes any key but `stub-reject`.
    const secret = `stub-key-${tag}`;
    const scorer = `e2e-llm-${tag}`;
    const scorerName = `${scorer} v1`;
    const code = `llm-${tag}`;
    const productName = `LLM product ${tag}`;

    await login(page, "/dashboard");
    await openProviders(page);

    // 1. A credential: Anthropic and Google fill in their endpoints and need a key;
    //    the secret is write-only, and the test answers through the stub.
    await checkProviderChoices(page);
    const row = await addCredential(page, { label, secret });
    await expect(row.getByTestId("llm-credential-provider")).toHaveText(
      "OpenAI-compatible",
    );
    await expect(row.getByTestId("llm-secret-prefix")).toHaveText(
      `${secret.slice(0, Math.min(8, Math.floor(secret.length / 4)))}…`,
    );
    await expect(row.getByTestId("llm-credential-usage")).toHaveText(
      "0 of 200 calls today (UTC)",
    );
    await row.getByRole("button", { name: `Test ${label}` }).click();
    await expect(row.getByTestId("llm-test-result")).toHaveText(
      /^Answered in [\d,]+ ms \(HTTP 200\)\.$/,
    );
    await expect(row.getByTestId("llm-credential-usage")).toHaveText(
      "1 of 200 calls today (UTC)",
    );

    // 2. A key the stub refuses: the test says so, and the credential is revoked after asking.
    const refused = await addCredential(page, {
      label: rejected,
      secret: REJECTED,
    });
    await refused.getByRole("button", { name: `Test ${rejected}` }).click();
    await expect(refused.getByTestId("llm-test-result")).toHaveText(
      /^Credential refused in [\d,]+ ms \(HTTP 401\): the provider refused the secret/,
    );
    await expect(refused.getByTestId("llm-credential-error")).toContainText(
      "The provider refused the secret (401 or 403). llm_auth",
    );
    await refused.getByRole("button", { name: `Revoke ${rejected}` }).click();
    const revokeDialog = page.getByTestId("revoke-credential-dialog");
    await expect(revokeDialog).toContainText(
      "every call through it is refused from now on",
    );
    await revokeDialog
      .getByRole("button", { name: "Revoke credential" })
      .click();
    await expect(revokeDialog).toBeHidden();
    await expect(refused.getByTestId("llm-credential-status")).toHaveText(
      "Revoked",
    );
    await expect(refused.getByTestId("llm-secret-prefix")).toHaveText("erased");

    // 3. The owner consents to the stub's host, typing the organization's slug.
    await expect(consentRow(page)).toHaveCount(1);
    if ((await consentRow(page).getAttribute("data-state")) === "granted") {
      await revokeConsent(page); // an earlier run's consent: start from none
    }
    await expect(row.getByTestId("llm-credential-consent")).toContainText(
      "No consent for its host",
    );
    const consent = await openConsent(page, "Grant");
    // The API's statement, as it is written, and what revoking does.
    const statement = consent.getByTestId("consent-statement");
    await expect(statement).toContainText(
      `What you consent to, for ${STUB_HOST}`,
    );
    // Version 4 (slice 4.11) says what a provider keeps of a batch.
    await expect(consent).toContainText("Statement version 4");
    const words = consent.getByTestId("consent-statement-text");
    await expect(words).toContainText(
      "the customer's turns are sent to this host",
    );
    await expect(words).toContainText(
      "Not detected, and sent as spoken: names",
    );
    await expect(words).toContainText(
      "The provider's own terms and retention apply",
    );
    await expect(words).toContainText(
      "the provider keeps the batch's results for its own retention period",
    );
    await expect(words).toContainText("At a gateway host");
    await expect(statement).toContainText(
      "Revoking consent stops calls to this host at once",
    );
    const grant = consent.getByRole("button", { name: "Grant consent" });
    await expect(grant).toBeDisabled();
    await consent.getByLabel(`Type ${slug} to consent`).fill(slug);
    await grant.click();
    await expect(consent).toBeHidden();
    await expect(consentRow(page).getByTestId("consent-state")).toHaveText(
      "Granted",
    );
    await expect(
      consentRow(page).getByTestId("consent-row-byline"),
    ).toContainText(`Granted by ${email}`);
    await expect(row.getByTestId("llm-credential-consent")).toContainText(
      "An owner consented",
    );

    // 4. An LLM scorer from the credential: a candidate, with its provider's fields.
    await row
      .getByRole("button", { name: `Create a scorer from ${label}` })
      .click();
    const scorerDialog = page.getByTestId("llm-scorer-dialog");
    await scorerDialog.getByLabel("Name").fill(scorer);
    await scorerDialog.getByLabel("Version").fill("v1");
    await scorerDialog
      .getByRole("button", { name: "Register candidate" })
      .click();
    await expect(page).toHaveURL(/\/models\/[0-9a-f-]{36}$/);
    const modelPath = new URL(page.url()).pathname;
    const detail = shown(page, "model-detail");
    await expect(detail.getByTestId("model-status")).toHaveText("Candidate");
    await expect(detail.getByTestId("model-llm-provider")).toHaveText(
      "OpenAI-compatible",
    );
    await expect(detail.getByTestId("model-llm-host")).toHaveText(STUB_HOST);
    await expect(detail.getByTestId("model-llm-model")).toHaveText(STUB_MODEL);
    await expect(detail.getByTestId("model-llm-prompt")).toHaveText(
      /^wts-llm-\d+$/,
    );

    // 5. A product of the run's own; its default campaign shadows the LLM scorer.
    await openFromSidebar(page, "Products", /\/products$/);
    const productForm = shown(page, "product-form");
    await productForm.getByLabel(/^code/i).fill(code);
    await productForm.getByLabel(/^name/i).fill(productName);
    await productForm.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);
    const productPath = new URL(page.url()).pathname;
    // Two calls are scored before anything shadows the campaign: no row of the
    // LLM scorer exists for them, which is what a backfill is for.
    const pastCalls = [
      await scoreCall(page, {
        code,
        customer: `E2E llm ${tag} past 1`,
        email: `e2e-llm-${tag}-p1@example.com`,
        line: `Yes please, send me the ${tag} card details, this is an earlier call.`,
      }),
      await scoreCall(page, {
        code,
        customer: `E2E llm ${tag} past 2`,
        email: `e2e-llm-${tag}-p2@example.com`,
        line: `Maybe later, I am not sure about the ${tag} card yet.`,
      }),
    ];
    await page.goto(productPath);
    await shown(page, "campaigns-table")
      .getByRole("link", { name: "Default" })
      .click();
    await expect(page).toHaveURL(/\/campaigns\/[0-9a-f-]{36}$/);
    await shadow(page, scorerName);

    // 6. A call is scored; the LLM's rationale shows on its Shadow card, grounded.
    const first = await scoreCall(page, {
      code,
      customer: `E2E llm ${tag} 1`,
      email: `e2e-llm-${tag}-1@example.com`,
      line: `Yes please, send me the ${tag} card details today.`,
    });
    const llmRow = await shadowRowOf(page, first, scorerName);
    await expect(llmRow.getByTestId("shadow-label")).toHaveText(
      /^(Interested|Uncertain|Disengaged)$/,
    );
    const answer = shown(page, "shadow-llm-row");
    await expect(answer).toHaveCount(1);
    await expect(answer.getByTestId("llm-answered-by")).toHaveText(
      `OpenAI-compatible · ${STUB_MODEL}`,
    );
    await expect(answer.getByTestId("llm-rationale")).toHaveText(
      "The stub read the customer as interested.",
    );
    await expect(answer.getByTestId("llm-grounded")).toHaveText("Grounded");
    await expect(answer.getByTestId("llm-quotes")).toContainText(
      `send me the ${tag} card details today.`,
    );
    await expect(answer.getByTestId("llm-own-label")).toContainText(
      "Its own label: Interested",
    );

    // 6b. A past period is scored with the scorer, as shadow rows only: its estimate counts
    //     the two earlier calls, a confirmation says what starting does, and its rows read
    //     on the comparison and on a call's Shadow card.
    await openComparison(page, modelPath);
    const past = shown(page, "score-past-period");
    await expect(past).toContainText(
      "Only shadow rows are written: nothing this model says decides anything.",
    );
    await chooseCampaign(past.getByLabel("Campaign"), productName);
    // The batch interface is not offered before an estimate says the model has one.
    await expect(
      past.getByLabel("How it is scored").locator("option"),
    ).toHaveCount(1);
    await past.getByRole("button", { name: "Estimate" }).click();
    const figures = past.getByTestId("backfill-estimate");
    await expect(figures.getByTestId("backfill-estimate-count")).toHaveText(
      "2 calls",
    );
    await expect(
      figures.getByTestId("backfill-estimate-requests"),
    ).toContainText("Up to 2 requests");
    // A jobs estimate has no batch size to show.
    await expect(figures.getByTestId("backfill-estimate-bytes")).toHaveCount(0);
    await expect(
      figures.getByTestId("backfill-estimate-characters"),
    ).toContainText("characters");
    await expect(figures.getByTestId("backfill-estimate-cap")).toContainText(
      "requests left today (UTC)",
    );
    await expect(figures.getByTestId("backfill-estimate-consent")).toHaveText(
      "Granted for the credential's host.",
    );
    await past.getByRole("button", { name: "Review and start" }).click();
    const start = page.getByTestId("start-backfill-dialog");
    await expect(start.getByTestId("start-backfill-count")).toContainText(
      `2 calls of ${productName} · Default`,
    );
    await expect(start.getByTestId("start-shadow-only")).toContainText(
      "Only shadow rows are written. Nothing this scoring says decides anything",
    );
    await expect(start.getByTestId("start-cap")).toContainText(
      "Every request counts against the credential's daily cap: up to 2 requests",
    );
    await expect(start.getByTestId("start-destination")).toContainText(
      STUB_HOST,
    );
    await expect(start.getByTestId("start-batch")).toHaveCount(0);
    await start.getByRole("button", { name: "Score 2 calls" }).click();
    await expect(start).toBeHidden();
    await expect(past.getByTestId("backfill-started")).toContainText(
      "Started: 2 calls are being scored.",
    );
    const backfillRow = past.getByTestId("backfill-row");
    await expect(backfillRow).toHaveCount(1);
    await expect(backfillRow.getByTestId("backfill-name")).toContainText(
      `${productName} · Default`,
    );
    // The row follows the backfill until it ends: its jobs run behind everything live.
    await expect(backfillRow.getByTestId("backfill-status")).toHaveText(
      "Completed",
      { timeout: BACKFILL_TIMEOUT },
    );
    await expect(backfillRow.getByTestId("backfill-progress-text")).toHaveText(
      "2 of 2 scored",
    );
    await expect(backfillRow.getByTestId("backfill-error")).toHaveCount(0);
    // Its rows read on the comparison: the live one and the two backfilled, of three calls.
    const comparison = shown(page, "model-comparison");
    await chooseCampaign(comparison.getByLabel("Campaign"), productName);
    await expect(comparison.getByTestId("comparison-scored-value")).toHaveText(
      "3",
    );
    await expect(
      comparison.getByTestId("comparison-coverage-detail"),
    ).toContainText("3 of 3");
    // And on a backfilled call's own page: the LLM's answer, grounded.
    await page.goto(pastCalls[0]);
    const backfilled = await shadowRowOf(page, pastCalls[0], scorerName);
    await expect(backfilled.getByTestId("shadow-label")).toHaveText(
      /^(Interested|Uncertain|Disengaged)$/,
    );
    const backfilledAnswer = shown(page, "shadow-llm-row");
    await expect(backfilledAnswer).toHaveCount(1);
    await expect(backfilledAnswer.getByTestId("llm-answered-by")).toHaveText(
      `OpenAI-compatible · ${STUB_MODEL}`,
    );

    // 7. The owner revokes consent: the call count stands where the shadow left it.
    await openProviders(page);
    await revokeConsent(page);
    await expect(
      consentRow(page).getByTestId("consent-row-byline"),
    ).toContainText(`Revoked by ${email}`);
    // The page may first show the count cached from an earlier visit, then the
    // refetched one: wait for the refetch rather than read the first value.
    await expect
      .poll(() => callsToday(row), {
        message: "the test and the first shadow call",
        timeout: 15_000,
      })
      .toBeGreaterThanOrEqual(2);
    const callsBefore = await callsToday(row);

    // 8. The next call's LLM shadow is refused. An opt-out after it is the
    //    `llm` queue's next job: a guard decides it, so it needs no consent
    //    and sends nothing, and its row says when the queue has passed the
    //    refused job.
    const second = await scoreCall(page, {
      code,
      customer: `E2E llm ${tag} 2`,
      email: `e2e-llm-${tag}-2@example.com`,
      line: `Yes please, send me the ${tag} card brochure as well.`,
    });
    const third = await scoreCall(page, {
      code,
      customer: `E2E llm ${tag} 3`,
      email: `e2e-llm-${tag}-3@example.com`,
      line: `Please stop calling me about the ${tag} card, take my number off your list.`,
    });
    const optOut = await shadowRowOf(page, third, scorerName);
    await expect(optOut).toContainText("by the opt-out rule");
    await expect(shown(page, "shadow-llm-row")).toHaveCount(0);
    await page.goto(second);
    await expect(shown(page, "assessment-model")).toBeVisible();
    // Read, and empty: no row came from the refused job.
    await expect(shown(page, "shadow-empty")).toBeVisible();
    await expect(
      shown(page, "shadow-row").filter({ hasText: scorerName }),
    ).toHaveCount(0);
    await expect(shown(page, "shadow-llm-row")).toHaveCount(0);

    // A refused call sends nothing and writes no call row, and the opt-out
    // made no request: today's count has not moved.
    await openProviders(page);
    await expect(credentialRow(page, label)).toHaveCount(1);
    expect(await callsToday(credentialRow(page, label))).toBeLessThanOrEqual(
      callsBefore,
    );
  });
});
