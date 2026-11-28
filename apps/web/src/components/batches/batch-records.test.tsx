import type { BatchRecordOut, RecordOutcome } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { batchRecord } from "@/test/batches";

const mocks = vi.hoisted(() => ({ listRecords: vi.fn() }));

/** The records request: the batch, its filter, and the cursor of a later page. */
interface RecordsCall {
  path: { batch_id: string };
  query: { outcome: RecordOutcome | null; limit: number };
  pageParam: unknown;
}

vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    batchesRecordsListInfiniteOptions: (
      options: Pick<RecordsCall, "path" | "query">,
    ) => ({
      queryKey: actual.batchesRecordsListInfiniteQueryKey(options),
      queryFn: ({ pageParam }: { pageParam: unknown }) =>
        mocks.listRecords({ ...options, pageParam }),
    }),
  };
});

import { BatchRecordsCard, BatchRecordsTable } from "./batch-records";

const PHONE_RULE = "a valid phone number or email address is required";

/** A JSONL file's records, one of each outcome, in file order. */
const RECORDS: BatchRecordOut[] = [
  batchRecord({
    position: 1,
    outcome: "created",
    communication_id: "k1",
    attempts: 1,
    finished_at: "2026-11-21T10:30:05Z",
  }),
  batchRecord({
    position: 2,
    outcome: "duplicate",
    communication_id: "k1",
    attempts: 1,
    finished_at: "2026-11-21T10:30:06Z",
  }),
  batchRecord({
    position: 3,
    outcome: "rejected",
    error_code: "invalid_input",
    error: "The communication is incomplete",
    errors: [{ field: "phone", message: PHONE_RULE }],
    attempts: 1,
    finished_at: "2026-11-21T10:30:06Z",
  }),
  batchRecord({
    position: 4,
    outcome: "identity_conflict",
    conflict_id: "f1",
    error_code: "identity_conflict",
    error: "The phone and the email belong to different customers",
    attempts: 1,
  }),
  batchRecord({
    position: 5,
    outcome: "failed",
    error_code: "internal_error",
    error: "Ingestion failed; it can be retried",
    attempts: 3,
  }),
  batchRecord({ position: 6, outcome: "pending" }),
  batchRecord({
    position: 7,
    outcome: "cancelled",
    error_code: "cancelled",
    error: "Cancelled before it was ingested",
  }),
];

function page(items: BatchRecordOut[], next: string | null = null) {
  return { success: true, data: { items, next_cursor: next } };
}

function newClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

/** The table's body rows, by position. */
function bodyRows(): HTMLElement[] {
  const table = screen.getByTestId("batch-records-table");
  return within(within(table).getAllByRole("rowgroup")[1]).getAllByRole("row");
}

describe("BatchRecordsTable", () => {
  function renderTable(records: BatchRecordOut[] = RECORDS) {
    render(<BatchRecordsTable records={records} />);
    return bodyRows();
  }

  it("lists each record by its position and line, with its outcome", () => {
    const rows = renderTable();

    expect(
      rows.map((row) => {
        const cells = within(row).getAllByRole("cell");
        return [
          cells[0].textContent,
          cells[1].textContent,
          cells[2].textContent,
        ];
      }),
    ).toEqual([
      ["1", "Line 1", "Created"],
      ["2", "Line 2", "Duplicate"],
      ["3", "Line 3", "Rejected"],
      ["4", "Line 4", "Identity conflict"],
      ["5", "Line 5", "Failed"],
      ["6", "Line 6", "Pending"],
      ["7", "Line 7", "Cancelled"],
    ]);
  });

  it("names a zip member, and nothing for a record sent as JSON", () => {
    const [member, json] = renderTable([
      batchRecord({ position: 1, line: null, member: "calls/0001.txt" }),
      batchRecord({ position: 2, line: null, member: "" }),
    ]);

    expect(within(member).getAllByRole("cell")[1]).toHaveTextContent(
      "calls/0001.txt",
    );
    expect(within(json).getAllByRole("cell")[1]).toHaveTextContent("—");
  });

  it("opens the communication a record created, or the stored one a duplicate repeats", () => {
    const [created, duplicate] = renderTable();

    expect(
      within(created).getByRole("link", { name: "Open the communication" }),
    ).toHaveAttribute("href", "/communications/k1");
    expect(
      within(duplicate).getByRole("link", { name: "a stored communication" }),
    ).toHaveAttribute("href", "/communications/k1");
    expect(duplicate).toHaveTextContent("nothing new was stored");
  });

  it("names every field at fault in a rejected record, never a value", () => {
    const rejected = renderTable()[2];

    expect(within(rejected).getByTestId("record-error")).toHaveTextContent(
      "The communication is incomplete",
    );
    expect(
      within(within(rejected).getByTestId("record-problems"))
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual([`phone: ${PHONE_RULE}`]);
    expect(within(rejected).queryByRole("link")).toBeNull();
  });

  it("links a record recorded as an identity conflict to the conflict's page", () => {
    const conflict = renderTable()[3];

    expect(
      within(conflict).getByRole("link", { name: "identity conflict f1" }),
    ).toHaveAttribute("href", "/review/conflicts/f1");
  });

  it("says why a record failed, and after how many attempts", () => {
    const failed = renderTable()[4];

    expect(within(failed).getByTestId("record-error")).toHaveTextContent(
      "Ingestion failed; it can be retried",
    );
    expect(within(failed).getByTestId("record-attempts")).toHaveTextContent(
      "Given up after 3 attempts.",
    );
  });

  it("says a pending record waits, and why a record was cancelled", () => {
    const rows = renderTable();

    expect(rows[5]).toHaveTextContent("Waiting to be ingested");
    expect(rows[6]).toHaveTextContent("Cancelled before it was ingested");
  });

  it("draws outcomes in neutral tones: the decision colours belong to decision pills", () => {
    renderTable();

    for (const badge of screen.getAllByTestId("record-outcome")) {
      expect(badge.className).not.toMatch(/emerald|red-|amber/);
    }
  });
});

describe("BatchRecordsCard", () => {
  beforeEach(() => {
    mocks.listRecords.mockReset();
    mocks.listRecords.mockResolvedValue(page(RECORDS));
  });

  function renderCard() {
    render(
      <QueryClientProvider client={newClient()}>
        <BatchRecordsCard batchId="b1" />
      </QueryClientProvider>,
    );
  }

  it("reads the batch's records in file order", async () => {
    renderCard();

    expect(await screen.findByTestId("batch-records-table")).toBeVisible();
    expect(bodyRows()).toHaveLength(RECORDS.length);
    expect(mocks.listRecords).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { batch_id: "b1" },
        query: { outcome: null, limit: 200 },
      }),
    );
  });

  it("narrows the records to one outcome", async () => {
    const user = userEvent.setup();
    renderCard();
    await screen.findByTestId("batch-records-table");
    mocks.listRecords.mockResolvedValue(page([RECORDS[2]]));

    await user.selectOptions(screen.getByLabelText("Outcome"), "rejected");

    await vi.waitFor(() => expect(bodyRows()).toHaveLength(1));
    expect(mocks.listRecords).toHaveBeenLastCalledWith(
      expect.objectContaining({ query: { outcome: "rejected", limit: 200 } }),
    );
  });

  it("says when no record has the outcome chosen", async () => {
    const user = userEvent.setup();
    renderCard();
    await screen.findByTestId("batch-records-table");
    mocks.listRecords.mockResolvedValue(page([]));

    await user.selectOptions(screen.getByLabelText("Outcome"), "failed");

    expect(
      await screen.findByText("No record has this outcome."),
    ).toBeInTheDocument();
  });

  it("loads the next records from the cursor", async () => {
    mocks.listRecords
      .mockResolvedValueOnce(page(RECORDS.slice(0, 2), "cursor-3"))
      .mockResolvedValueOnce(page(RECORDS.slice(2)));
    const user = userEvent.setup();
    renderCard();
    await screen.findByTestId("batch-records-table");
    expect(bodyRows()).toHaveLength(2);

    await user.click(screen.getByRole("button", { name: "Load more" }));

    await vi.waitFor(() => expect(bodyRows()).toHaveLength(RECORDS.length));
    expect(mocks.listRecords).toHaveBeenLastCalledWith(
      expect.objectContaining({ pageParam: "cursor-3" }),
    );
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("shows why the records could not be read", async () => {
    mocks.listRecords.mockRejectedValue({
      success: false,
      error: {
        code: "not_found",
        title: "Not found",
        detail: "Batch not found",
      },
    });
    renderCard();

    expect(await screen.findByText("Batch not found")).toBeInTheDocument();
  });
});
