/*
 * The inbox (ADR-0027, slice 3.3): the owner turns discovery on in
 * Settings → Organization, reads where files go, asks for a scan now, and
 * turns it off again. A browser cannot drop files into the stack's object
 * store, so what a scan finds is the backend tests' concern.
 *
 * The `lab` organization is shared by parallel journeys: the inbox goes off
 * again whatever happens, through the page and, should the page fail, the
 * API, and a refusal there fails the run rather than leave the inbox on.
 */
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

test.describe("inbox journey", () => {
  test.afterEach(async ({ page }) => {
    // The page's own session; a session write needs its CSRF token.
    const csrf = await page.request.get("/api/v1/csrf");
    expect(csrf.ok(), `GET /api/v1/csrf answered ${csrf.status()}`).toBe(true);
    const token: string = (await csrf.json()).data.csrf_token;
    const off = await page.request.patch("/api/v1/orgs/current", {
      headers: { "X-CSRFToken": token },
      data: { inbox_enabled: false },
    });
    expect(off.ok(), `turning the inbox off answered ${off.status()}`).toBe(
      true,
    );
  });

  test("turn the inbox on, read where files go, ask for a scan now, turn it off", async ({
    page,
  }) => {
    await login(page, "/settings/organization");
    const card = page.getByTestId("inbox-setting");
    const toggle = card.getByRole("switch", { name: "Scan the inbox" });

    // On: the switch moves once the API has saved it.
    if ((await toggle.getAttribute("aria-checked")) !== "true") {
      await toggle.click();
      await expect(card.getByTestId("inbox-saved")).toHaveText(
        "The inbox is on: it is scanned on its schedule.",
      );
    }
    await expect(toggle).toHaveAttribute("aria-checked", "true");

    // Where files go: the organization's own prefix in its object store.
    await expect(card.getByTestId("inbox-prefix")).toHaveText(
      /^inbox\/[0-9a-f-]{36}\/$/,
    );
    await expect(card).toContainText(".jsonl");
    await expect(card.getByTestId("inbox-scanned")).toHaveText(
      /^(Not scanned yet|Last scan .+)$/,
    );

    // A scan now: queued, or one already waits (another run's, say), or
    // the worker has already been through it.
    await card.getByRole("button", { name: "Scan now" }).click();
    await expect(card.getByTestId("inbox-scan-notice")).toHaveText(
      /^(Scan queued: it runs in a moment\.|A scan is already waiting; it covers the same files\.|Scan finished\.)$/,
    );
    await expect(
      card
        .getByRole("table", { name: "Latest files" })
        .or(card.getByText("No scan has found a file yet.")),
    ).toBeVisible();

    // Off again: nothing is scanned, and there is no scan to ask for.
    await toggle.click();
    await expect(card.getByTestId("inbox-saved")).toHaveText(
      "The inbox is off: it is not scanned.",
    );
    await expect(toggle).toHaveAttribute("aria-checked", "false");
    await expect(card.getByRole("button", { name: "Scan now" })).toHaveCount(0);
  });
});
