/*
 * Model registry and promotion (ADR-0030, slice 4.2): the owner sees the
 * seeded candidate (`seed_demo --candidate`: `demo-tfidf` `wts-train-1`, with
 * the val run that evaluated it) and cannot pick it in a policy form;
 * promotes it with a reason and its run; picks it for a campaign and scores
 * a call with it; is refused a demotion while the campaign uses it; moves
 * the campaign back to the default model with a new policy version, and
 * demotes it.
 *
 * The model is shared by the `lab` organization. Other journeys never pick
 * it, so it may be active while they run; this one leaves it a candidate,
 * and a run that stopped half-way (or a local rerun) is tidied first: any
 * campaign still using it moves back to the default model, then it is
 * demoted. The run's product, campaign and customer email are its own.
 *
 * Shadow scoring (ADR-0032, slice 4.4): the owner shadows the same model,
 * candidate or active, on a campaign of the run's own (a candidate may
 * shadow, and a shadow never decides, so the two journeys may run side by
 * side), scores two calls there, waits for both shadow assessments (they
 * come after each decision commits), reads them on the calls' pages and the
 * agreement on the model's comparison, and stops the rule: a campaign holds
 * three rules, and a rerun on a shared campaign would meet
 * `shadow_rule_exists`.
 */
import { expect, type Locator, type Page, test } from "@playwright/test";

const email = process.env.E2E_EMAIL ?? "e2e@intentguard.local";
const password = process.env.E2E_PASSWORD ?? "e2e-password-change-me";

const MODEL = "demo-tfidf";
const VERSION = "wts-train-1";
const MODEL_NAME = `${MODEL} ${VERSION}`;
/** The run `seed_demo --candidate` imports as the candidate's evidence. */
const RUN = /demo-candidate · val/;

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

/** Opens the candidate's page from the models list; answers its status. */
async function openModel(page: Page): Promise<string> {
  await openFromSidebar(page, "Models", /\/models$/);
  const row = shown(page, "model-row").filter({ hasText: VERSION });
  await expect(row).toHaveCount(1);
  await row.getByRole("link").click();
  await expect(page).toHaveURL(/\/models\/[0-9a-f-]{36}$/);
  const status = shown(page, "model-detail").getByTestId("model-status");
  await expect(status).toBeVisible();
  return (await status.getAttribute("data-status")) ?? "";
}

/**
 * Saves a new policy version on the campaign's page with the Model select's
 * option whose text matches `option`. The form shows once the page has read
 * the versions and the models, in the browser: the page is interactive.
 */
async function chooseModelAndSave(page: Page, option: RegExp) {
  const form = shown(page, "policy-form");
  const table = shown(page, "policies-table");
  await expect(form).toBeVisible();
  await expect(table).toBeVisible();
  const before = await table.getByRole("row").count();
  const select = form.getByLabel("Model", { exact: true });
  const label = await select
    .locator("option")
    .filter({ hasText: option })
    .first()
    .textContent();
  expect(label, `an option matching ${option}`).toBeTruthy();
  await select.selectOption({ label: label ?? "" });
  await form.getByRole("button", { name: /save as new version/i }).click();
  await expect(table.getByRole("row")).toHaveCount(before + 1);
}

/** Demotes the version on its page; answers the dialog, still open when refused. */
async function demote(page: Page, reason: string): Promise<Locator> {
  await shown(page, "model-detail")
    .getByRole("button", { name: "Demote" })
    .click();
  const dialog = page.getByTestId("demote-dialog");
  await dialog.getByLabel("Reason").fill(reason);
  await dialog.getByRole("button", { name: "Demote to candidate" }).click();
  return dialog;
}

/**
 * Leaves the candidate a candidate, whatever an earlier run left: each
 * campaign still using it moves back to the default model, then it is
 * demoted.
 */
async function ensureCandidate(page: Page) {
  const status = await openModel(page);
  if (status === "candidate") {
    return;
  }
  expect(status, "the demo model is active, not disabled").toBe("active");
  const detail = shown(page, "model-detail");
  const card = detail.getByTestId("model-campaigns");
  await expect(card).toHaveAttribute("data-state", "ready");
  const hrefs = await card
    .getByRole("link")
    .evaluateAll((links) =>
      links.map((link) => link.getAttribute("href") ?? ""),
    );
  for (const href of hrefs) {
    await page.goto(href);
    await chooseModelAndSave(page, /^The default model/);
  }
  await openModel(page);
  const dialog = await demote(page, "Tidying after an earlier journey run");
  await expect(dialog).toBeHidden();
  await expect(detail.getByTestId("model-status")).toHaveAttribute(
    "data-status",
    "candidate",
  );
}

/** How long a scored call's page may take: the redirect, then the deciding assessment. */
const SCORE_TIMEOUT = 20_000 + 30_000;
/** How long a call's shadow row may take: the shadow worker runs at the lowest priority. */
const SHADOW_TIMEOUT = 90_000;

/** A call's transcript for `customer`, naming the run's tag. */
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
    email,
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
  await ingest.getByLabel(/^customer email/i).fill(email);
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
 * Waits for the call's shadow assessment by the model on its page. The card
 * follows its rows for a while after scoring ends; shadow jobs run at the
 * lowest priority, so behind other journeys' work the page is read again.
 */
async function shadowRowOf(page: Page, path: string): Promise<Locator> {
  const row = shown(page, "shadow-row").filter({ hasText: MODEL_NAME });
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

test.describe("model registry journey", () => {
  test("promote the seeded candidate with its run, score a call with it, refuse a demotion while it is used, move back and demote", async ({
    page,
  }) => {
    // A tidy-up, two policy versions, a scored call, a refusal and two status changes.
    test.slow();
    const stamp = Date.now().toString(36);
    const tag = `${stamp}${Math.floor(Math.random() * 1e6).toString(36)}`;
    const code = `models-${tag}`;
    const productName = `Models product ${tag}`;
    const campaignName = `${productName} · Default`;
    const customer = `E2E models ${tag}`;

    await login(page, "/models");
    await ensureCandidate(page);

    // 1. The seeded candidate is listed, with its checksum, status and evidence.
    const detail = shown(page, "model-detail");
    await expect(detail.getByTestId("model-status")).toHaveText("Candidate");
    await expect(detail.getByTestId("model-checksum")).toHaveText(
      /^[0-9a-f]{64}$/,
    );
    const modelPath = new URL(page.url()).pathname;

    // 2. A new product's default campaign cannot pick it: a candidate never decides.
    await openFromSidebar(page, "Products", /\/products$/);
    const productForm = shown(page, "product-form");
    await productForm.getByLabel(/^code/i).fill(code);
    await productForm.getByLabel(/^name/i).fill(productName);
    await productForm.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);
    await shown(page, "campaigns-table")
      .getByRole("link", { name: "Default" })
      .click();
    await expect(page).toHaveURL(/\/campaigns\/[0-9a-f-]{36}$/);
    const campaignPath = new URL(page.url()).pathname;
    const modelSelect = shown(page, "policy-form").getByLabel("Model", {
      exact: true,
    });
    await expect(modelSelect.locator("option").first()).toHaveText(
      /^The default model/,
    );
    await expect(
      modelSelect.locator("option").filter({ hasText: MODEL }),
    ).toHaveCount(0);

    // 3. The owner promotes it with a reason and the run that evaluated it.
    await openModel(page);
    await detail.getByRole("button", { name: "Promote" }).click();
    const promoteDialog = page.getByTestId("promote-dialog");
    await promoteDialog
      .getByLabel("Reason")
      .fill(`Journey ${tag}: measured on the val split`);
    await promoteDialog.getByRole("checkbox", { name: RUN }).first().check();
    await promoteDialog
      .getByRole("button", { name: "Promote to active" })
      .click();
    await expect(promoteDialog).toBeHidden();
    await expect(detail.getByTestId("model-status")).toHaveText("Active");
    const history = detail.getByTestId("promotion-history");
    await expect(history.getByTestId("promotion-entry").first()).toContainText(
      `Journey ${tag}: measured on the val split`,
    );
    await expect(history.getByTestId("promotion-entry").first()).toContainText(
      /Evidence: demo-candidate · val/,
    );

    // 4. The campaign picks it in a new policy version.
    await page.goto(campaignPath);
    await chooseModelAndSave(page, new RegExp(`\\(${MODEL_NAME}\\)`));
    await expect(shown(page, "campaign-model")).toHaveText(MODEL_NAME);
    await expect(
      shown(page, "policies-table").getByRole("row").nth(1),
    ).toContainText(MODEL_NAME);

    // 5. A call scored for the campaign, naming no model, is scored with it.
    await openFromSidebar(
      page,
      "Score a communication",
      /\/communications\/new$/,
    );
    const today = new Date().toISOString().slice(0, 10);
    const transcript = [
      `Customer Name: ${customer}`,
      `Date of Call: ${today}`,
      "---",
      "Agent: Hello, this is about our travel card. Shall I send you the details?",
      `Customer: Yes please, send the ${tag} card details to my email today.`,
    ].join("\n");
    const ingest = shown(page, "ingest-form");
    await ingest.getByLabel(/transcript file/i).setInputFiles({
      name: "call.txt",
      mimeType: "text/plain",
      buffer: Buffer.from(transcript, "utf-8"),
    });
    await expect(shown(page, "extract-preview")).toContainText(
      `Customer name: ${customer}`,
    );
    await ingest.getByLabel(/^product/i).selectOption(code);
    await expect(ingest.getByLabel("Model", { exact: true })).toHaveValue("");
    await expect(shown(page, "model-hint")).toHaveText(
      `${campaignName} scores with ${MODEL_NAME}.`,
    );
    await ingest.getByLabel(/^customer name/i).fill(customer);
    await ingest.getByLabel(/^phone/i).fill("");
    await ingest
      .getByLabel(/^customer email/i)
      .fill(`e2e-models-${tag}@example.com`);
    await ingest
      .getByRole("button", { name: /score the communication/i })
      .click();
    await expect(page).toHaveURL(/\/communications\/[0-9a-f-]{36}$/, {
      timeout: 20_000,
    });
    await expect(shown(page, "assessment-model")).toHaveText(MODEL_NAME, {
      timeout: 30_000,
    });

    // 6. A demotion is refused while the campaign uses it, naming the campaign.
    await page.goto(modelPath);
    await expect(
      detail.getByTestId("model-campaigns").getByRole("link", {
        name: campaignName,
      }),
    ).toBeVisible();
    const refused = await demote(page, `Journey ${tag}: taking it back`);
    await expect(refused.getByTestId("demote-notice")).toContainText(
      `${campaignName} still scores with this model.`,
    );
    await refused.getByRole("button", { name: "Cancel" }).click();
    await expect(refused).toBeHidden();
    await expect(detail.getByTestId("model-status")).toHaveText("Active");

    // 7. The campaign moves back to the default model; then the demotion goes through.
    await page.goto(campaignPath);
    await chooseModelAndSave(page, /^The default model/);
    await expect(shown(page, "campaign-model")).toHaveText("default");
    await page.goto(modelPath);
    await expect(detail.getByTestId("model-campaigns")).toContainText(
      "No campaign's policy names it.",
    );
    const demoted = await demote(page, `Journey ${tag}: moved back first`);
    await expect(demoted).toBeHidden();
    await expect(detail.getByTestId("model-status")).toHaveText("Candidate");
    await expect(history.getByTestId("promotion-entry").first()).toContainText(
      /Demoted Active → Candidate/,
    );
  });

  test("shadow the seeded model on a campaign of its own, score two calls, read both shadow assessments and the agreement, and stop it", async ({
    page,
  }) => {
    // Two calls, each scored (at most SCORE_TIMEOUT) and then shadowed (at
    // most SHADOW_TIMEOUT), and the pages around them: a product, a rule, the
    // comparison and a stop.
    test.setTimeout(2 * (SCORE_TIMEOUT + SHADOW_TIMEOUT) + 60_000);
    const stamp = Date.now().toString(36);
    const tag = `${stamp}${Math.floor(Math.random() * 1e6).toString(36)}`;
    const code = `shadow-${tag}`;
    const productName = `Shadow product ${tag}`;
    const campaignName = `${productName} · Default`;

    await login(page, "/products");

    // 1. A product of the run's own, and its default campaign's page.
    const productForm = shown(page, "product-form");
    await productForm.getByLabel(/^code/i).fill(code);
    await productForm.getByLabel(/^name/i).fill(productName);
    await productForm.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);
    await shown(page, "campaigns-table")
      .getByRole("link", { name: "Default" })
      .click();
    await expect(page).toHaveURL(/\/campaigns\/[0-9a-f-]{36}$/);
    const campaignPath = new URL(page.url()).pathname;

    // 2. The owner shadows the seeded model on every call of the campaign.
    const card = shown(page, "shadow-models");
    await expect(card.getByTestId("shadow-rules-empty")).toBeVisible();
    const form = card.getByTestId("shadow-rule-form");
    const select = form.getByLabel("Model to shadow");
    const option = await select
      .locator("option")
      .filter({ hasText: `(${MODEL_NAME})` })
      .first()
      .textContent();
    expect(option, "the seeded model is offered").toBeTruthy();
    await select.selectOption({ label: option ?? "" });
    await expect(form.getByLabel("Prompt style")).toHaveCount(0);
    await form.getByLabel("Sample (% of calls)").fill("100");
    await form.getByRole("button", { name: "Start shadowing" }).click();
    const rule = card
      .getByTestId("shadow-rule-row")
      .filter({ hasText: MODEL_NAME });
    await expect(rule).toHaveCount(1);
    await expect(rule.getByTestId("shadow-rule-stopped")).toHaveText(
      "Shadowing",
    );
    await expect(rule).toContainText("100%");

    // 3. Two calls scored for the campaign; the default model decides them.
    const calls: string[] = [];
    for (const [index, line] of [
      `Yes please, send the ${tag} card details to my email today.`,
      // A model judges both (no opt-out or bare reply): agreement covers both.
      `I am not sure about the ${tag} card yet, maybe later in the year.`,
    ].entries()) {
      calls.push(
        await scoreCall(page, {
          code,
          customer: `E2E shadow ${tag} ${index + 1}`,
          email: `e2e-shadow-${tag}-${index + 1}@example.com`,
          line,
        }),
      );
      // 4. Its shadow assessment comes after the decision, beside it.
      const row = await shadowRowOf(page, calls[index]);
      await expect(row.getByTestId("shadow-label")).toHaveText(
        /^(Interested|Uncertain|Disengaged)$/,
      );
      await expect(row.getByTestId("shadow-score-read")).toHaveText(
        /^\d\.\d{2} (raw|calibrated)/,
      );
      await expect(row.getByTestId("shadow-beside")).toHaveText(
        /^(Same label|Differs: the deciding model said \w+)$/,
      );
      await expect(shown(page, "shadow-card")).toContainText(
        "They never decide",
      );
    }

    // 5. Both read again on their pages.
    for (const path of calls) {
      await page.goto(path);
      await expect(
        shown(page, "shadow-row").filter({ hasText: MODEL_NAME }),
      ).toHaveCount(1);
    }

    // 6. The comparison, from the rule's link: both calls shadowed, the agreement over two.
    await page.goto(campaignPath);
    await shown(page, "shadow-models")
      .getByTestId("shadow-rule-row")
      .filter({ hasText: MODEL_NAME })
      .getByRole("link", { name: `Comparison for ${MODEL_NAME}` })
      .click();
    await expect(page).toHaveURL(/\/models\/[0-9a-f-]{36}\?tab=comparison/);
    const comparison = shown(page, "model-comparison");
    await expect(comparison.getByTestId("comparison-scope")).toContainText(
      campaignName,
      { timeout: 15_000 },
    );
    await expect(comparison.getByTestId("comparison-scored-value")).toHaveText(
      "2",
    );
    await expect(
      comparison.getByTestId("comparison-coverage-detail"),
    ).toContainText("2 of 2");
    await expect(
      comparison.getByTestId("comparison-agreement-value"),
    ).toHaveText(/^(0|50|100)%$/);
    await expect(
      comparison.getByTestId("comparison-agreement-detail"),
    ).toContainText(/^[0-2] of 2/);
    await expect(comparison.getByTestId("comparison-changes")).toBeVisible();

    // 7. The rule stops, after asking, and is kept.
    await page.goto(campaignPath);
    const stopping = shown(page, "shadow-models")
      .getByTestId("shadow-rule-row")
      .filter({ hasText: MODEL_NAME });
    await stopping.getByRole("button", { name: `Stop ${MODEL_NAME}` }).click();
    const dialog = page.getByTestId("stop-shadow-dialog");
    await dialog.getByRole("button", { name: "Stop shadowing" }).click();
    await expect(dialog).toBeHidden();
    await expect(stopping).toHaveAttribute("data-state", "stopped");
    await expect(
      stopping.getByRole("button", { name: `Stop ${MODEL_NAME}` }),
    ).toHaveCount(0);
  });
});
