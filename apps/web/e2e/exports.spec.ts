/*
 * Exports (ADR-0023). Each run downloads two files, and the API takes ten
 * exports an hour from each member (the `export` throttle rate, counted in
 * the api process). A local loop of reruns that starts answering 429
 * `rate_limited` ("Too many exports for now") is cleared by restarting the
 * api container, as the login rate limit is:
 * `docker compose --env-file .env -f infra/compose.yaml restart api`.
 */
import { readFile } from "node:fs/promises";
import { type Download, expect, type Page, test } from "@playwright/test";

const email = process.env.E2E_EMAIL ?? "e2e@intentguard.local";
const password = process.env.E2E_PASSWORD ?? "e2e-password-change-me";

const MINUTE = 60_000;

/** Import format v1's header, which the attempt export writes as it is. */
const HEADER =
  "event_id,occurred_at,channel,outcome,mid,phone,email,full_name,product_code,campaign_id,duration_seconds,agent_ref";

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

/**
 * Chooses `format` in the page's Export menu and waits for the browser's
 * download. Next keeps a page it left recently in the document, hidden, which
 * a role query passes over: the button is the shown page's.
 */
async function exportAs(page: Page, format: "CSV" | "JSONL") {
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export", exact: true }).click();
  await page.getByRole("menuitem", { name: format, exact: true }).click();
  return download;
}

/** A downloaded file's text and its lines, the CSV's CRLF line ends taken off. */
async function contents(download: Download) {
  const text = await readFile(await download.path(), "utf-8");
  return { text, lines: text.split(/\r?\n/).filter((line) => line !== "") };
}

/** Narrows the shown page's list to one campaign, named with its product. */
async function chooseCampaign(page: Page, label: string) {
  await page
    .getByRole("combobox", { name: "Campaign", exact: true })
    .selectOption({ label });
}

test.describe("exports journey", () => {
  test("export a campaign's statuses with the run's MID, then its attempts, which import again as duplicates", async ({
    page,
  }) => {
    // Two imports and two downloads: more than one page's time.
    test.slow();
    const stamp = Date.now().toString(36);
    // 2…: no other journey starts a phone with 2 (they use 3 to 9), and these
    // can run in the same millisecond.
    const digits = `2${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 900 + 100)}`;
    const phone = `+91 ${digits.slice(0, 5)} ${digits.slice(5)}`;
    const code = `exports-${stamp}`;
    const productName = `Exports product ${stamp}`;
    const campaign = `${productName} · Default`;
    const name = `E2E exports ${stamp}`;

    // A product whose default campaign takes the attempts: a campaign of this
    // run alone, so each export holds this run's rows only.
    await login(page, "/products");
    await page.getByLabel(/^code/i).fill(code);
    await page.getByLabel(/^name/i).fill(productName);
    await page.getByRole("button", { name: /create product/i }).click();
    await expect(page).toHaveURL(/\/products\/[0-9a-f-]{36}$/);

    // Two calls to a new phone within the last hour (a time in the future is
    // refused); the second reached the customer. The first row creates the
    // customer, who takes the name.
    const start = Math.floor((Date.now() - 40 * MINUTE) / MINUTE) * MINUTE;
    const attempts = ["no_answer", "connected"].map((outcome, i) => ({
      eventId: `e2e-export-${stamp}-${i + 1}`,
      occurredAt: rfc3339(start + i * 10 * MINUTE),
      outcome,
    }));
    const csv = [
      HEADER,
      ...attempts.map((a) =>
        [
          a.eventId,
          a.occurredAt,
          "call",
          a.outcome,
          "",
          phone,
          "",
          name,
          code,
          "",
          a.outcome === "connected" ? "95" : "",
          "e2e",
        ].join(","),
      ),
    ].join("\n");

    // The import page, reached through the sidebar and the Import button,
    // client-side navigations: a full load followed at once by the upload can
    // hand the file to the input before the form has hydrated.
    await page.getByRole("link", { name: "Contacts" }).first().click();
    await expect(page).toHaveURL(/\/contacts$/);
    await page.getByRole("link", { name: "Import attempts" }).click();
    await expect(page).toHaveURL(/\/contacts\/import$/);
    const form = page.getByTestId("contact-import-form");
    const report = page.getByTestId("import-report");
    await form.getByLabel(/attempts file/i).setInputFiles({
      name: `attempts-${stamp}.csv`,
      mimeType: "text/csv",
      buffer: Buffer.from(csv, "utf-8"),
    });
    await form.getByRole("button", { name: "Import attempts" }).click();
    await expect(report.getByTestId("import-count-total")).toHaveText("2");
    await expect(report.getByTestId("import-count-created")).toHaveText("2");

    // 1. The campaign's status rows: one, the new customer's. Its MID opens
    //    the customer; the CSV holds that MID, with the name and the product.
    await page.getByRole("link", { name: "Customer status" }).first().click();
    await expect(page).toHaveURL(/\/status$/);
    await chooseCampaign(page, campaign);
    const statusRow = page
      .getByTestId("status-table")
      .getByRole("row")
      .filter({ hasText: name });
    await expect(statusRow).toHaveCount(1);
    const mid =
      (await statusRow
        .getByRole("link", { name: /^MID-\d+$/ })
        .textContent()) ?? "";
    expect(mid).toMatch(/^MID-\d+$/);

    const statusFile = await exportAs(page, "CSV");
    expect(statusFile.suggestedFilename()).toMatch(
      /^intentguard-customer-status-.+\.csv$/,
    );
    const status = await contents(statusFile);
    expect(status.lines[0]).toMatch(/^mid,full_name,product_code,/);
    expect(status.lines).toHaveLength(2);
    expect(status.lines[1]).toContain(mid);
    expect(status.lines[1]).toContain(name);
    expect(status.lines[1]).toContain(code);

    // 2. The campaign's attempts, in the import format under the MID, with no
    //    phone, email or name: both calls, and nothing else.
    await page.getByRole("link", { name: "Contacts" }).first().click();
    await expect(page).toHaveURL(/\/contacts$/);
    await chooseCampaign(page, campaign);
    await expect(
      page.getByTestId("contacts-table").getByRole("row").filter({
        hasText: name,
      }),
    ).toHaveCount(2);

    const attemptsFile = await exportAs(page, "CSV");
    const exported = attemptsFile.suggestedFilename();
    expect(exported).toMatch(/^intentguard-contact-attempts-.+\.csv$/);
    const attemptRows = await contents(attemptsFile);
    expect(attemptRows.lines[0]).toBe(HEADER);
    expect(attemptRows.lines).toHaveLength(3);
    for (const attempt of attempts) {
      const line = attemptRows.lines.find((l) =>
        l.startsWith(`${attempt.eventId},`),
      );
      expect(line).toContain(`,${mid},`);
    }
    expect(attemptRows.text).not.toContain(digits);
    expect(attemptRows.text).not.toContain(name);

    // That very file, imported again: every event id is known, so nothing is
    // created and every row is a duplicate.
    await page.getByRole("link", { name: "Import attempts" }).click();
    await expect(page).toHaveURL(/\/contacts\/import$/);
    await form.getByLabel(/attempts file/i).setInputFiles({
      name: exported,
      mimeType: "text/csv",
      buffer: await readFile(await attemptsFile.path()),
    });
    await form.getByRole("button", { name: "Import attempts" }).click();
    await expect(report.getByTestId("import-count-total")).toHaveText("2");
    await expect(report.getByTestId("import-count-created")).toHaveText("0");
    await expect(report.getByTestId("import-count-duplicates")).toHaveText("2");
    for (const count of ["event_conflicts", "identity_conflicts", "rejected"]) {
      await expect(report.getByTestId(`import-count-${count}`)).toHaveText("0");
    }
  });
});
