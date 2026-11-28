/*
 * Experiments (ADR-0028, ADR-0031, slice 4.3): after `seed_demo --candidate`
 * the owner opens the Experiments screen from the sidebar, narrows it to
 * the candidate's model, opens the run that evaluated it (`demo-candidate`,
 * the val split of `wts-synthetic` v1) and reads its dataset version and
 * commit, as the API recorded them; follows the run's model to the
 * candidate's page, which lists the run and its calibration (or says it
 * has none); and, when the stack holds a calibrate run, reads its
 * reliability table.
 *
 * The journey only reads: it writes nothing another journey could see, so
 * it runs beside them in any order.
 */
import { expect, type Locator, type Page, test } from "@playwright/test";

const email = process.env.E2E_EMAIL ?? "e2e@intentguard.local";
const password = process.env.E2E_PASSWORD ?? "e2e-password-change-me";

const MODEL = "demo-tfidf";
const VERSION = "wts-train-1";
/** The experiment of the run `seed_demo --candidate` imports as the candidate's evidence. */
const EXPERIMENT = "demo-candidate";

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

/** The run as the API recorded it: what the page must show. */
async function recorded(page: Page, runId: string) {
  const response = await page.request.get(`/api/v1/experiments/runs/${runId}`);
  expect(response.ok(), "the run reads through the API").toBe(true);
  const body = (await response.json()) as {
    data: {
      commit: string;
      dirty: boolean | null;
      data_version: { dataset_name: string; version: number } | null;
    };
  };
  return body.data;
}

test.describe("experiments journey", () => {
  test("open the candidate's run from the Experiments screen and read its dataset version and commit", async ({
    page,
  }) => {
    await login(page, "/dashboard");

    // 1. The owner manages research: the sidebar offers the experiments.
    await page.getByRole("link", { name: "Experiments", exact: true }).click();
    await expect(page).toHaveURL(/\/experiments$/);
    const runs = shown(page, "runs-card");
    await expect(runs).toBeVisible();

    // 2. Narrowed to the candidate's model, its experiment lists the val run.
    await runs.getByLabel("Model", { exact: true }).selectOption(MODEL);
    const group = runs.locator(
      `[data-testid="experiment-group"][data-experiment="${EXPERIMENT}"]`,
    );
    await expect(group).toBeVisible();
    const row = group.getByTestId("run-row").first();
    await expect(row.getByTestId("run-data")).toHaveText(
      "wts-synthetic v1 · Validation",
    );
    await expect(row.getByTestId("run-purpose")).toHaveText("Selection");
    await row.getByRole("link").first().click();
    await expect(page).toHaveURL(/\/experiments\/runs\/[0-9a-f-]{36}$/);
    const runPath = new URL(page.url()).pathname;
    const runId = runPath.split("/").pop() ?? "";

    // 3. Its page reads the dataset version and the commit the run recorded.
    const detail = shown(page, "run-detail");
    await expect(detail.getByTestId("run-title")).toHaveText(EXPERIMENT);
    const run = await recorded(page, runId);
    expect(run.data_version?.dataset_name).toBe("wts-synthetic");
    await expect(detail.getByTestId("run-dataset-version")).toContainText(
      `${run.data_version?.dataset_name} v${run.data_version?.version}`,
    );
    await expect(detail.getByTestId("run-data-sha256")).toHaveText(
      /^[0-9a-f]{64}$/,
    );
    await expect(detail.getByTestId("run-commit")).toContainText(
      run.commit || "Not recorded",
    );
    await expect(detail.getByTestId("run-tree")).toBeVisible();
    await expect(detail.getByTestId("run-figure-accuracy")).toBeVisible();
    await expect(detail.getByTestId("run-confusion")).toBeVisible();
    // Item rows by key, never a text.
    await expect(
      detail.getByTestId("run-rows").getByTestId("run-row-item").first(),
    ).toContainText(/wts-\d{3}/);

    // 4. The run's model is the candidate; its page lists the run and its calibration.
    await detail
      .getByTestId("run-model")
      .getByRole("link", { name: `${MODEL} ${VERSION}` })
      .click();
    await expect(page).toHaveURL(/\/models\/[0-9a-f-]{36}$/);
    const model = shown(page, "model-detail");
    await expect(
      model.getByTestId("model-runs").locator(`a[href="${runPath}"]`).first(),
    ).toBeVisible();
    const calibration = model.getByTestId("model-calibration");
    await expect(calibration).toBeVisible();
    const entries = calibration.getByTestId("calibration-entry");
    if ((await entries.count()) > 0) {
      await expect(
        entries.first().getByTestId("calibration-fit"),
      ).toBeVisible();
      await expect(
        entries.first().getByTestId("calibration-brier"),
      ).toBeVisible();
    } else {
      await expect(calibration.getByTestId("calibration-none")).toBeVisible();
    }

    // 5. A calibrate run in the stack, if there is one, shows its reliability table.
    await page.getByRole("link", { name: "Experiments", exact: true }).click();
    await expect(page).toHaveURL(/\/experiments$/);
    await shown(page, "runs-card")
      .getByLabel("Kind", { exact: true })
      .selectOption("calibrate");
    // Rows of the narrowed list only: a calibrate run's link names its kind.
    const calibrated = shown(page, "runs-card")
      .getByTestId("run-row")
      .filter({ has: page.getByRole("link", { name: /^Calibration/ }) });
    await expect(
      calibrated.first().or(shown(page, "runs-empty")),
    ).toBeVisible();
    if ((await calibrated.count()) > 0) {
      await calibrated.first().getByRole("link").first().click();
      await expect(page).toHaveURL(/\/experiments\/runs\/[0-9a-f-]{36}$/);
      const fitted = shown(page, "run-calibration");
      await expect(fitted.getByTestId("run-calibration-method")).toBeVisible();
      await expect(fitted.getByTestId("reliability-bin").first()).toBeVisible();
    }
  });
});
