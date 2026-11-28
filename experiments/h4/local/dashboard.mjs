// Dashboard first render on the Compose stack (H4; 06's budget is under 1.5 s).
//
//   node experiments/h4/local/dashboard.mjs --base-url http://localhost:8088 --runs 10
//
// Signs in as the bootstrapped owner, then loads /dashboard `runs` times after one
// warm-up. Each run is timed from the navigation's start until the KPI cards show
// numbers, which is when the page is usable. Prints one JSON object with the timings
// in milliseconds; harness.py records it with the stack's configuration.

import { chromium } from "@playwright/test";

function option(name, fallback) {
  const at = process.argv.indexOf(`--${name}`);
  return at > 0 ? process.argv[at + 1] : fallback;
}

const baseURL = option("base-url", "http://localhost:8088");
const runs = Number(option("runs", "10"));
const email = process.env.E2E_EMAIL ?? "e2e@intentguard.local";
const password = process.env.E2E_PASSWORD ?? "e2e-password-change-me";

async function usable(page) {
  await page.waitForFunction(
    () =>
      /\d/.test(
        document.querySelector('[data-testid="kpi-interested"]')?.textContent ?? "",
      ),
    undefined,
    { timeout: 30_000 },
  );
}

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ baseURL });
  await page.goto("/login?next=%2Fdashboard");
  await page.getByLabel(/email/i).fill(email);
  await page.getByLabel(/password/i).fill(password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await page.waitForURL(/\/dashboard$/);
  await usable(page); // warm-up: the first render after sign-in compiles nothing, but fills caches

  const timings = [];
  for (let run = 0; run < runs; run += 1) {
    const started = performance.now();
    await page.goto("/dashboard", { waitUntil: "commit" });
    await usable(page);
    const elapsed = performance.now() - started;
    const navigation = await page.evaluate(() => {
      const [entry] = performance.getEntriesByType("navigation");
      return entry
        ? {
            ttfb: entry.responseStart - entry.startTime,
            dom_content_loaded: entry.domContentLoadedEventEnd - entry.startTime,
            load: entry.loadEventEnd - entry.startTime,
          }
        : null;
    });
    timings.push({ usable_ms: Math.round(elapsed), navigation });
  }
  process.stdout.write(`${JSON.stringify({ runs, timings })}\n`);
} finally {
  await browser.close();
}
