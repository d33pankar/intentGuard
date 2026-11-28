import {
  type ContactImportOut,
  communicationsListInfiniteQueryKey,
  contactAttemptsListInfiniteQueryKey,
  contactAttemptsListQueryKey,
  contactAttemptsSummaryQueryKey,
  customerStatusListInfiniteQueryKey,
  customerStatusListQueryKey,
  customerStatusSummaryQueryKey,
  customersGetQueryKey,
  customersListInfiniteQueryKey,
  dashboardSummaryQueryKey,
  identityConflictsListQueryKey,
  reviewsQueueConflictsInfiniteQueryKey,
  reviewsSummaryQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const importAttempts = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  contactAttemptsImportMutation: () => ({
    mutationFn: (options: unknown) => importAttempts(options),
  }),
}));

import { ContactImportForm } from "./contact-import-form";

const CSV = [
  "event_id,occurred_at,channel,outcome,mid,phone,email,full_name,product_code,campaign_id,duration_seconds,agent_ref",
  "crm-1,2026-10-30T09:00:00+05:30,call,connected,,+91 98765 43210,,,gold-card,,120,agent-7",
].join("\n");

function attemptsFile(name = "attempts.csv"): File {
  return new File([CSV], name, { type: "text/csv" });
}

/** What other screens cache that an import changes. */
const CHANGED_BY_AN_IMPORT = [
  contactAttemptsListInfiniteQueryKey({
    query: { outcome: null, channel: null, customer: null, limit: 50 },
  }),
  contactAttemptsListQueryKey({ query: { customer: "MID-000007", limit: 10 } }),
  contactAttemptsSummaryQueryKey({ query: { customer: "MID-000007" } }),
  customersListInfiniteQueryKey({ query: { q: null, limit: 50 } }),
  customersGetQueryKey({ path: { mid: "MID-000007" } }),
  identityConflictsListQueryKey({ query: { status: "open" } }),
  // A row refused as an identity conflict waits in the queue's conflicts
  // tab, and the sidebar badge counts it.
  reviewsQueueConflictsInfiniteQueryKey({
    query: { assignee: "any", overdue: null, q: null, limit: 50 },
  }),
  reviewsSummaryQueryKey(),
  // Attempts make a pair contacted or not contacted: the status page, a
  // customer's campaign card and the dashboard's counts move.
  customerStatusListInfiniteQueryKey({
    query: { status: null, campaign_id: null, limit: 50 },
  }),
  customerStatusListQueryKey({ query: { customer: "MID-000007" } }),
  customerStatusSummaryQueryKey({ query: {} }),
  dashboardSummaryQueryKey({ query: {} }),
];
/** Read elsewhere, but an import does not change it: attempts never make communications. */
const UNCHANGED = [
  communicationsListInfiniteQueryKey({
    query: { status: null, customer: null, limit: 50 },
  }),
];

const OUTCOME_RULE =
  "must be one of connected, no_answer, busy, declined, voicemail, unreachable, wrong_number";

/**
 * A file of five rows: one created, one replayed, one stating other facts
 * under a known event id, one of an identity conflict, one rejected. Only
 * the last three are listed.
 */
const REPORT: ContactImportOut = {
  import_id: "i1",
  total: 5,
  created: 1,
  duplicates: 1,
  event_conflicts: 1,
  identity_conflicts: 1,
  rejected: 1,
  results: [
    {
      row: 4,
      event_id: "crm-2",
      status: "event_conflict",
      attempt_id: "a2",
      customer_mid: null,
      conflict_id: null,
      problems: [
        { field: "outcome", message: "already recorded with another outcome" },
      ],
    },
    {
      row: 5,
      event_id: "crm-3",
      status: "identity_conflict",
      attempt_id: null,
      customer_mid: null,
      conflict_id: "conflict-7",
      problems: [],
    },
    {
      row: 6,
      event_id: "crm-4",
      status: "rejected",
      attempt_id: null,
      customer_mid: null,
      conflict_id: null,
      problems: [
        { field: "outcome", message: OUTCOME_RULE },
        {
          field: "occurred_at",
          message: "must be an RFC 3339 time with a UTC offset",
        },
      ],
    },
  ],
  results_truncated: false,
};

function newClient(): QueryClient {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  for (const key of [...CHANGED_BY_AN_IMPORT, ...UNCHANGED]) {
    client.setQueryData(key, { data: null });
  }
  return client;
}

function renderForm(client = newClient(), canIngest = true) {
  render(
    <QueryClientProvider client={client}>
      <ContactImportForm canIngest={canIngest} />
    </QueryClientProvider>,
  );
  return client;
}

function invalidated(client: QueryClient, key: readonly unknown[]) {
  return client.getQueryState(key)?.isInvalidated;
}

/** Chooses `file` and submits it. */
async function importFile(
  user: ReturnType<typeof userEvent.setup>,
  file: File = attemptsFile(),
) {
  await user.upload(screen.getByLabelText(/attempts file/i), file);
  await user.click(screen.getByRole("button", { name: "Import attempts" }));
}

function count(report: HTMLElement, key: string): string | null {
  return within(report).getByTestId(`import-count-${key}`).textContent;
}

describe("ContactImportForm", () => {
  beforeEach(() => {
    importAttempts.mockReset();
  });

  it("imports the file and reports every count, and why each listed row was kept out", async () => {
    importAttempts.mockResolvedValue({ success: true, data: REPORT });
    const user = userEvent.setup();
    const file = attemptsFile();
    renderForm();

    await importFile(user, file);

    const report = await screen.findByTestId("import-report");
    // The very file chosen: a File has no own fields for a deep match to compare.
    expect(importAttempts).toHaveBeenCalledTimes(1);
    expect(importAttempts.mock.calls[0][0].body.file).toBe(file);
    expect(
      [
        "total",
        "created",
        "duplicates",
        "event_conflicts",
        "identity_conflicts",
        "rejected",
      ].map((key) => count(report, key)),
    ).toEqual(["5", "1", "1", "1", "1", "1"]);
    // Said beside the button too: the report may start below the fold.
    expect(screen.getByTestId("import-summary")).toHaveTextContent(
      "5 rows: 1 created, 1 duplicate, 1 event conflict, 1 identity conflict, 1 rejected.",
    );

    const body = within(screen.getByTestId("import-results")).getAllByRole(
      "rowgroup",
    )[1];
    const [contradicted, conflicted, rejected] =
      within(body).getAllByRole("row");
    // A known event id stating other facts names the facts, never their values.
    expect(within(contradicted).getByTestId("row-status")).toHaveTextContent(
      "Event conflict",
    );
    expect(contradicted).toHaveTextContent(
      "outcome: already recorded with another outcome",
    );
    expect(within(conflicted).getByTestId("row-status")).toHaveTextContent(
      "Identity conflict",
    );
    // The conflict's id, which opens its page on the review queue.
    expect(within(conflicted).getByTestId("row-conflict")).toHaveTextContent(
      "identity conflict conflict-7",
    );
    expect(
      within(conflicted).getByRole("link", {
        name: "identity conflict conflict-7",
      }),
    ).toHaveAttribute("href", "/review/conflicts/conflict-7");
    // A row kept out for other reasons links nowhere.
    expect(within(contradicted).queryByRole("link")).toBeNull();
    expect(within(rejected).queryByRole("link")).toBeNull();
    expect(within(rejected).getByTestId("row-status")).toHaveTextContent(
      "Rejected",
    );
    expect(
      within(within(rejected).getByTestId("row-problems"))
        .getAllByRole("listitem")
        .map((line) => line.textContent),
    ).toEqual([
      `outcome: ${OUTCOME_RULE}`,
      "occurred_at: must be an RFC 3339 time with a UTC offset",
    ]);
    expect(screen.queryByTestId("results-truncated")).toBeNull();
    expect(screen.getByTestId("import-notice")).toBeEmptyDOMElement();
  });

  it("holds the file and the button while importing, then empties the input for the next file", async () => {
    const pending = Promise.withResolvers<unknown>();
    importAttempts.mockReturnValue(pending.promise);
    const user = userEvent.setup();
    renderForm();

    await importFile(user);

    expect(
      await screen.findByRole("button", { name: "Importing…" }),
    ).toBeDisabled();
    // A file chosen now would sit beside the other file's report.
    expect(screen.getByLabelText(/attempts file/i)).toBeDisabled();

    pending.resolve({ success: true, data: REPORT });

    expect(await screen.findByTestId("import-report")).toBeVisible();
    const input = screen.getByLabelText<HTMLInputElement>(/attempts file/i);
    expect(input).toBeEnabled();
    expect(input.files).toHaveLength(0);
    expect(
      screen.getByRole("button", { name: "Import attempts" }),
    ).toBeEnabled();
  });

  it("asks for the file again before importing it again, and keeps the report meanwhile", async () => {
    importAttempts.mockResolvedValue({ success: true, data: REPORT });
    const user = userEvent.setup();
    renderForm();
    await importFile(user);
    await screen.findByTestId("import-report");

    // The browser refuses a chosen file edited since: a corrected file is chosen again.
    await user.click(screen.getByRole("button", { name: "Import attempts" }));

    expect(screen.getByTestId("import-notice")).toHaveTextContent(
      "Choose a .csv or .jsonl file of contact attempts",
    );
    expect(screen.getByTestId("import-report")).toBeVisible();
    expect(importAttempts).toHaveBeenCalledTimes(1);
  });

  it("clears the last report and its summary when another file is chosen", async () => {
    importAttempts.mockResolvedValue({ success: true, data: REPORT });
    const user = userEvent.setup();
    renderForm();
    await importFile(user);
    await screen.findByTestId("import-report");

    await user.upload(
      screen.getByLabelText(/attempts file/i),
      attemptsFile("next.csv"),
    );

    expect(screen.queryByTestId("import-report")).toBeNull();
    expect(screen.getByTestId("import-summary")).toBeEmptyDOMElement();
  });

  it("marks what other screens show of attempts, customers, conflicts and statuses stale after an import", async () => {
    importAttempts.mockResolvedValue({ success: true, data: REPORT });
    const user = userEvent.setup();
    const client = renderForm();

    await importFile(user);

    await screen.findByTestId("import-report");
    for (const key of CHANGED_BY_AN_IMPORT) {
      expect(invalidated(client, key)).toBe(true);
    }
    for (const key of UNCHANGED) {
      expect(invalidated(client, key)).toBe(false);
    }
  });

  it("reports a replayed file as duplicates, with no row to list", async () => {
    importAttempts.mockResolvedValue({
      success: true,
      data: {
        ...REPORT,
        total: 4,
        created: 0,
        duplicates: 4,
        event_conflicts: 0,
        identity_conflicts: 0,
        rejected: 0,
        results: [],
      },
    });
    const user = userEvent.setup();
    renderForm();

    await importFile(user);

    const report = await screen.findByTestId("import-report");
    expect(count(report, "created")).toBe("0");
    expect(count(report, "duplicates")).toBe("4");
    expect(within(report).getByText("No row needs attention.")).toBeVisible();
    expect(screen.queryByTestId("import-results")).toBeNull();
    expect(screen.getByTestId("import-summary")).toHaveTextContent(
      "4 rows: 0 created, 4 duplicates.",
    );
  });

  it("says when the report lists only the first rows that need attention", async () => {
    importAttempts.mockResolvedValue({
      success: true,
      data: { ...REPORT, results_truncated: true },
    });
    const user = userEvent.setup();
    renderForm();

    await importFile(user);

    expect(await screen.findByTestId("results-truncated")).toHaveTextContent(
      "Only the first 3 rows that need attention are listed",
    );
  });

  it("shows why the API could not read the file, and records nothing as changed", async () => {
    importAttempts.mockRejectedValue({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "Missing column(s): agent_ref",
        fields: [],
        instance: null,
      },
    });
    const user = userEvent.setup();
    const client = renderForm();

    await importFile(user);

    await vi.waitFor(() =>
      expect(screen.getByTestId("import-notice")).toHaveTextContent(
        "Missing column(s): agent_ref",
      ),
    );
    expect(screen.queryByTestId("import-report")).toBeNull();
    for (const key of CHANGED_BY_AN_IMPORT) {
      expect(invalidated(client, key)).toBe(false);
    }
  });

  it("asks for a file, and refuses one of another type, before sending anything", async () => {
    // The picker offers .csv and .jsonl only; a dropped or renamed file can still be anything.
    const user = userEvent.setup({ applyAccept: false });
    renderForm();

    await user.click(screen.getByRole("button", { name: "Import attempts" }));
    expect(screen.getByTestId("import-notice")).toHaveTextContent(
      "Choose a .csv or .jsonl file of contact attempts",
    );

    await importFile(user, attemptsFile("attempts.xlsx"));
    expect(screen.getByTestId("import-notice")).toHaveTextContent(
      /^Choose a \.csv or \.jsonl file$/,
    );
    expect(importAttempts).not.toHaveBeenCalled();
  });

  it("tells a member without communications.ingest who imports, and offers no file input", () => {
    renderForm(newClient(), false);

    expect(
      screen.getByText(/imported by owners, admins and analysts/i),
    ).toBeVisible();
    expect(screen.queryByLabelText(/attempts file/i)).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Import attempts" }),
    ).toBeNull();
  });
});
