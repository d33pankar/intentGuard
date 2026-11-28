import {
  type IngestedFileOut,
  orgsCurrentQueryKey,
  reviewsSummaryQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { hydrateRoot, type Root } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BATCH_MAX_MIB } from "@/lib/batches";
import { formatDate } from "@/lib/format";
import {
  COPIED_NOTICE_MS,
  INBOX_FILES_PAGE_SIZE,
  SCAN_NOTICES,
  SCAN_POLL_MS,
  SCAN_WATCH_MS,
} from "@/lib/inbox";
import { signedInAs } from "@/test/session";

const mocks = vi.hoisted(() => ({
  refresh: vi.fn(),
  update: vi.fn(),
  scan: vi.fn(),
  listFiles: vi.fn(),
  getOrg: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: mocks.refresh }),
}));
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    orgsUpdateMutation: () => ({
      mutationFn: (options: unknown) => mocks.update(options),
    }),
    inboxScanMutation: () => ({
      mutationFn: (options: unknown) => mocks.scan(options),
    }),
    inboxFilesListInfiniteOptions: (options: { query: { limit: number } }) => ({
      queryKey: actual.inboxFilesListInfiniteQueryKey(options),
      queryFn: ({ pageParam }: { pageParam: unknown }) =>
        mocks.listFiles({ query: options.query, pageParam }),
    }),
    orgsCurrentOptions: () => ({
      queryKey: actual.orgsCurrentQueryKey(),
      queryFn: () => mocks.getOrg(),
    }),
  };
});

import { InboxSetting } from "./inbox-setting";

const PREFIX = "inbox/o-1/";

function file(fields: Partial<IngestedFileOut>): IngestedFileOut {
  return {
    id: "f1",
    name: "calls-november.jsonl",
    size: 2048,
    modified_at: "2026-11-21T09:58:00Z",
    status: "ingested",
    reason: "",
    batch_id: "b1",
    created_at: "2026-11-21T10:00:00Z",
    ...fields,
  };
}

/** One of each: ingested, failed with its batch, skipped, and a name retention emptied. */
const FILES = [
  file({}),
  file({
    id: "f2",
    name: "broken.csv",
    status: "failed",
    reason: "The header names unknown columns: colour",
    batch_id: "b2",
    size: 512,
  }),
  file({
    id: "f3",
    name: "recording.mp3",
    status: "skipped",
    reason: "Only .jsonl, .csv, .zip and .txt files are read",
    batch_id: null,
    size: 3 * 1024 * 1024,
  }),
  file({ id: "f4", name: "", batch_id: "b4" }),
];

function filesPage(
  items: IngestedFileOut[] = FILES,
  nextCursor: string | null = null,
) {
  return { success: true, data: { items, next_cursor: nextCursor } };
}

/** The organization as GET /orgs/current answers, read after a scan was asked for. */
function orgRead(scannedAt: string | null) {
  const org = signedInAs("owner").memberships[0].org;
  return {
    success: true,
    data: { ...org, inbox_enabled: true, inbox_scanned_at: scannedAt },
  };
}

/** A refusal as the generated client throws it: the envelope's problem. */
function problem(code: string, detail: string) {
  return { success: false, error: { code, title: code, detail } };
}

/** Some minutes before the clock reads now, as the API writes a time. */
function minutesAgo(minutes: number): string {
  return new Date(Date.now() - minutes * 60_000).toISOString();
}

interface Shown {
  inboxEnabled?: boolean;
  inboxScannedAt?: string | null;
  canManage?: boolean;
}

function card(client: QueryClient, shown: Shown) {
  return (
    <QueryClientProvider client={client}>
      <InboxSetting
        inboxEnabled={shown.inboxEnabled ?? true}
        inboxPrefix={PREFIX}
        inboxScannedAt={shown.inboxScannedAt ?? null}
        canManage={shown.canManage ?? true}
      />
    </QueryClientProvider>
  );
}

function testClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
}

/** The card as the settings page shows it; `rerender` brings the page's next props. */
function renderSetting(shown: Shown = {}) {
  const client = testClient();
  client.setQueryData(reviewsSummaryQueryKey(), { data: null });
  client.setQueryData(orgsCurrentQueryKey(), { data: null });
  const view = render(card(client, shown));
  return {
    client,
    rerender: (next: Shown) =>
      view.rerender(card(client, { ...shown, ...next })),
  };
}

const toggle = () => screen.getByRole("switch", { name: "Scan the inbox" });
const scanButton = () => screen.queryByRole("button", { name: "Scan now" });

/** The latest files' body rows. */
async function fileRows(): Promise<HTMLElement[]> {
  const table = await screen.findByTestId("inbox-files");
  return within(within(table).getAllByRole("rowgroup")[1]).getAllByRole("row");
}

describe("InboxSetting", () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) {
      mock.mockReset();
    }
    mocks.listFiles.mockResolvedValue(filesPage());
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  describe("what it says", () => {
    it("says where to drop files and what a scan takes, and the schedule once, as the operator may change it", async () => {
      renderSetting();

      expect(screen.getByTestId("inbox-prefix")).toHaveTextContent(PREFIX);
      const setting = screen.getByTestId("inbox-setting");
      for (const kind of [".jsonl", ".csv", ".zip", ".txt", ".eml"]) {
        expect(setting).toHaveTextContent(kind);
      }
      expect(setting).toHaveTextContent(
        "A file changed in the last minute waits for the next scan",
      );
      expect(setting).toHaveTextContent(
        "each version of a file is ingested once",
      );
      expect(setting).toHaveTextContent(
        `files over ${BATCH_MAX_MIB} MiB are skipped`,
      );
      expect(setting).toHaveTextContent("Scans never move or delete a file");
      expect(
        setting.textContent?.match(/hourly unless your operator changed it/g),
      ).toHaveLength(1);
      expect(setting).not.toHaveTextContent(/every hour/);
      await fileRows();
    });

    it("says when the inbox was last scanned, relative and in full", async () => {
      const scannedAt = minutesAgo(5);
      renderSetting({ inboxScannedAt: scannedAt });

      const scanned = screen.getByTestId("inbox-scanned");
      expect(scanned).toHaveTextContent(
        `Last scan 5 min ago (${formatDate(scannedAt)})`,
      );
      expect(within(scanned).getByText(formatDate(scannedAt))).toHaveAttribute(
        "datetime",
        scannedAt,
      );
      await fileRows();
    });

    it("says when the inbox was never scanned", async () => {
      renderSetting({ inboxScannedAt: null });

      expect(screen.getByTestId("inbox-scanned")).toHaveTextContent(
        "Not scanned yet",
      );
      await fileRows();
    });
  });

  describe("on the server", () => {
    const SCANNED = "2026-11-21T10:00:00Z";

    it("sends the last scan as a bare <time>: the reader's clock, locale and time zone are the browser's", () => {
      const container = document.createElement("div");
      container.innerHTML = renderToString(
        card(testClient(), { inboxScannedAt: SCANNED }),
      );

      const scanned = within(container).getByTestId("inbox-scanned");
      expect(scanned.querySelector("time")).toHaveAttribute(
        "datetime",
        SCANNED,
      );
      expect(scanned).toHaveTextContent(/^Last scan$/);
    });

    it("hydrates without a mismatch though the clock moved on, then says how long ago", async () => {
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(new Date("2026-11-21T10:05:00Z"));
      // The list stays in flight: nothing lands outside the hydration's act.
      mocks.listFiles.mockReturnValue(new Promise(() => {}));
      const container = document.createElement("div");
      container.innerHTML = renderToString(
        card(testClient(), { inboxScannedAt: SCANNED }),
      );
      document.body.append(container);
      vi.setSystemTime(new Date("2026-11-21T10:07:00Z"));
      const mismatches: unknown[] = [];
      let root: Root | undefined;

      await act(async () => {
        root = hydrateRoot(
          container,
          card(testClient(), { inboxScannedAt: SCANNED }),
          { onRecoverableError: (error) => mismatches.push(error) },
        );
      });

      expect(mismatches).toEqual([]);
      expect(within(container).getByTestId("inbox-scanned")).toHaveTextContent(
        `Last scan 7 min ago (${formatDate(SCANNED)})`,
      );
      act(() => root?.unmount());
      container.remove();
    });
  });

  describe("the switch", () => {
    it.each([
      [false, true, "The inbox is on: it is scanned on its schedule."],
      [true, false, "The inbox is off: it is not scanned."],
    ])("switches the inbox from %s to %s once the API has saved it, and refreshes the page", async (from, to, said) => {
      const pending = Promise.withResolvers<unknown>();
      mocks.update.mockReturnValue(pending.promise);
      const user = userEvent.setup();
      const { client } = renderSetting({ inboxEnabled: from });

      await user.click(toggle());

      expect(mocks.update).toHaveBeenCalledWith(
        expect.objectContaining({ body: { inbox_enabled: to } }),
      );
      // The switch waits for the API: it moves once the change is saved.
      expect(toggle()).toHaveAttribute("aria-checked", String(from));
      pending.resolve({ success: true, data: { inbox_enabled: to } });

      await vi.waitFor(() =>
        expect(toggle()).toHaveAttribute("aria-checked", String(to)),
      );
      expect(screen.getByTestId("inbox-saved")).toHaveTextContent(said);
      expect(mocks.refresh).toHaveBeenCalledTimes(1);
      // What an organization update leaves stale, the card's read of it included.
      expect(client.getQueryState(orgsCurrentQueryKey())?.isInvalidated).toBe(
        true,
      );
      expect(
        client.getQueryState(reviewsSummaryQueryKey())?.isInvalidated,
      ).toBe(true);
    });

    it("alerts the API's refusal to switch, and keeps the switch as it was", async () => {
      mocks.update.mockRejectedValue(
        problem(
          "forbidden",
          "Only owners and admins can change the organization",
        ),
      );
      const user = userEvent.setup();
      renderSetting({ inboxEnabled: false });

      await user.click(toggle());

      expect(await screen.findByRole("alert")).toHaveTextContent(
        "Only owners and admins can change the organization",
      );
      expect(screen.getByTestId("inbox-saved")).toBeEmptyDOMElement();
      expect(toggle()).toHaveAttribute("aria-checked", "false");
      expect(mocks.refresh).not.toHaveBeenCalled();
    });

    it("offers a member who may not manage the organization the files, but no switch to turn and no scan", async () => {
      renderSetting({ canManage: false });

      expect(toggle()).toHaveAttribute("aria-disabled", "true");
      expect(scanButton()).toBeNull();
      expect(await fileRows()).toHaveLength(FILES.length);
    });

    it("offers no scan while the inbox is off", async () => {
      renderSetting({ inboxEnabled: false });

      expect(scanButton()).toBeNull();
      await fileRows();
    });

    it("offers Scan now while the inbox is on, and a new switch position clears what a scan said", async () => {
      mocks.scan.mockResolvedValue({ success: true, data: { queued: true } });
      mocks.getOrg.mockResolvedValue(orgRead(null));
      mocks.update
        .mockResolvedValueOnce({
          success: true,
          data: { inbox_enabled: false },
        })
        .mockResolvedValueOnce({
          success: true,
          data: { inbox_enabled: true },
        });
      const user = userEvent.setup();
      renderSetting({ inboxEnabled: true });
      await user.click(screen.getByRole("button", { name: "Scan now" }));
      expect(await screen.findByTestId("inbox-scan-notice")).toHaveTextContent(
        SCAN_NOTICES.queued,
      );

      await user.click(toggle());

      await vi.waitFor(() =>
        expect(toggle()).toHaveAttribute("aria-checked", "false"),
      );
      expect(scanButton()).toBeNull();
      expect(screen.getByTestId("inbox-scan-notice")).toBeEmptyDOMElement();

      await user.click(toggle());

      await vi.waitFor(() =>
        expect(toggle()).toHaveAttribute("aria-checked", "true"),
      );
      expect(scanButton()).toBeEnabled();
      expect(screen.getByTestId("inbox-scan-notice")).toBeEmptyDOMElement();
    });

    it("follows the page when another member turned the inbox off: no scan to offer", () => {
      const { rerender } = renderSetting({ inboxEnabled: true });

      rerender({ inboxEnabled: false });

      expect(toggle()).toHaveAttribute("aria-checked", "false");
      expect(scanButton()).toBeNull();
    });

    it("keeps its own position until the page brings a new one", async () => {
      mocks.update.mockResolvedValue({
        success: true,
        data: { inbox_enabled: false },
      });
      const user = userEvent.setup();
      const { rerender } = renderSetting({ inboxEnabled: true });
      await user.click(toggle());
      await vi.waitFor(() =>
        expect(toggle()).toHaveAttribute("aria-checked", "false"),
      );

      // The page still says on until its refresh lands: not news.
      rerender({ inboxEnabled: true });
      expect(toggle()).toHaveAttribute("aria-checked", "false");

      // The refresh lands; later another member turns it on, and this page is refreshed.
      rerender({ inboxEnabled: false });
      expect(toggle()).toHaveAttribute("aria-checked", "false");
      rerender({ inboxEnabled: true });
      expect(toggle()).toHaveAttribute("aria-checked", "true");
      expect(scanButton()).toBeInTheDocument();
    });
  });

  describe("a scan now", () => {
    it("asks for a scan, says it is queued, follows the files and the last scan for two minutes, then says it still waits", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      mocks.scan.mockResolvedValue({ success: true, data: { queued: true } });
      const scannedAt = minutesAgo(60);
      // The worker has not got to it: the last scan stays where it was.
      mocks.getOrg.mockResolvedValue(orgRead(scannedAt));
      const user = userEvent.setup({
        advanceTimers: (ms) => vi.advanceTimersByTime(ms),
      });
      renderSetting({ inboxScannedAt: scannedAt });
      await fileRows();
      expect(mocks.listFiles).toHaveBeenCalledTimes(1);
      expect(mocks.getOrg).not.toHaveBeenCalled();

      await user.click(screen.getByRole("button", { name: "Scan now" }));

      expect(await screen.findByTestId("inbox-scan-notice")).toHaveTextContent(
        "Scan queued: it runs in a moment.",
      );
      expect(mocks.scan).toHaveBeenCalledTimes(1);
      // The scan runs in the worker: the files and the last scan are read again.
      await vi.waitFor(() => expect(mocks.getOrg).toHaveBeenCalled());
      await act(() => vi.advanceTimersByTimeAsync(SCAN_POLL_MS));
      await vi.waitFor(() =>
        expect(mocks.listFiles.mock.calls.length).toBeGreaterThanOrEqual(2),
      );
      expect(screen.getByTestId("inbox-scan-notice")).toHaveTextContent(
        SCAN_NOTICES.queued,
      );

      // Two minutes on, the card says so and goes back to reading them as any query does.
      await act(() => vi.advanceTimersByTimeAsync(SCAN_WATCH_MS));
      expect(screen.getByTestId("inbox-scan-notice")).toHaveTextContent(
        "Still waiting for the worker; the list updates on its next scan.",
      );
      const reads = mocks.listFiles.mock.calls.length;
      await act(() => vi.advanceTimersByTimeAsync(SCAN_POLL_MS * 3));
      expect(mocks.listFiles).toHaveBeenCalledTimes(reads);
    });

    it("says the scan finished once the last scan moves on", async () => {
      mocks.scan.mockResolvedValue({ success: true, data: { queued: true } });
      mocks.getOrg.mockResolvedValue(orgRead(minutesAgo(1)));
      const user = userEvent.setup();
      renderSetting({ inboxScannedAt: minutesAgo(60) });

      await user.click(screen.getByRole("button", { name: "Scan now" }));

      await vi.waitFor(() =>
        expect(screen.getByTestId("inbox-scan-notice")).toHaveTextContent(
          "Scan finished.",
        ),
      );
      expect(screen.getByTestId("inbox-scanned")).toHaveTextContent(
        "Last scan 1 min ago",
      );
    });

    it("says when a scan already waits", async () => {
      mocks.scan.mockResolvedValue({ success: true, data: { queued: false } });
      mocks.getOrg.mockResolvedValue(orgRead(null));
      const user = userEvent.setup();
      renderSetting();

      await user.click(screen.getByRole("button", { name: "Scan now" }));

      expect(await screen.findByTestId("inbox-scan-notice")).toHaveTextContent(
        "A scan is already waiting; it covers the same files.",
      );
    });

    it("keeps the later scan time when a read after the scan answers an earlier one", async () => {
      mocks.scan.mockResolvedValue({ success: true, data: { queued: true } });
      const earlier = orgRead(minutesAgo(10));
      mocks.getOrg.mockResolvedValue(earlier);
      const user = userEvent.setup();
      const { client } = renderSetting({ inboxScannedAt: minutesAgo(1) });

      await user.click(screen.getByRole("button", { name: "Scan now" }));

      // The earlier read has landed in the cache and reached the card (the
      // query's notifications are batched on a timer), and the page's later
      // scan still shows.
      await vi.waitFor(() =>
        expect(client.getQueryData(orgsCurrentQueryKey())).toEqual(earlier),
      );
      await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
      expect(screen.getByTestId("inbox-scanned")).toHaveTextContent(
        "Last scan 1 min ago",
      );
    });

    it("turns the switch off when a scan finds the inbox off, says why, and refreshes the page", async () => {
      mocks.scan.mockRejectedValue(
        problem("inbox_disabled", "The inbox is off; turn it on first"),
      );
      const user = userEvent.setup();
      renderSetting({ inboxEnabled: true });

      await user.click(screen.getByRole("button", { name: "Scan now" }));

      expect(await screen.findByRole("alert")).toHaveTextContent(
        "The inbox is off; turn it on first",
      );
      expect(toggle()).toHaveAttribute("aria-checked", "false");
      expect(scanButton()).toBeNull();
      expect(mocks.refresh).toHaveBeenCalledTimes(1);
      expect(mocks.getOrg).not.toHaveBeenCalled();
    });

    it("alerts any other refusal of a scan, and keeps the switch", async () => {
      mocks.scan.mockRejectedValue(
        problem("rate_limited", "Too many requests; try again in a minute"),
      );
      const user = userEvent.setup();
      renderSetting({ inboxEnabled: true });

      await user.click(screen.getByRole("button", { name: "Scan now" }));

      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent(
        "Too many requests; try again in a minute",
      );
      expect(alert).toHaveAttribute("data-testid", "inbox-scan-error");
      expect(toggle()).toHaveAttribute("aria-checked", "true");
      expect(scanButton()).toBeEnabled();
      expect(mocks.refresh).not.toHaveBeenCalled();
    });
  });

  describe("the latest files", () => {
    it("lists them in a named table: what became of each, why, how big, when first seen, and its batch", async () => {
      renderSetting();

      const [ingested, failed, skipped, purged] = await fileRows();
      expect(mocks.listFiles).toHaveBeenCalledWith({
        query: { limit: INBOX_FILES_PAGE_SIZE },
        pageParam: { query: {} },
      });
      expect(
        screen.getByRole("table", { name: "Latest files" }),
      ).toBeInTheDocument();

      const cells = (row: HTMLElement) =>
        within(row)
          .getAllByRole("cell")
          .map((cell) => cell.textContent);
      const name = (row: HTMLElement) =>
        within(row).getByRole("rowheader").textContent;
      expect(name(ingested)).toBe("calls-november.jsonl");
      expect(cells(ingested)).toEqual([
        "Ingested",
        "2.0 KiB",
        formatDate("2026-11-21T10:00:00Z"),
        "Open batch for calls-november.jsonl",
      ]);
      expect(
        within(ingested).getByRole("link", {
          name: "Open batch for calls-november.jsonl",
        }),
      ).toHaveAttribute("href", "/batches/b1");
      expect(name(failed)).toBe(
        "broken.csvThe header names unknown columns: colour",
      );
      expect(
        within(failed).getByRole("link", { name: "Open batch for broken.csv" }),
      ).toHaveAttribute("href", "/batches/b2");
      expect(name(skipped)).toBe(
        "recording.mp3Only .jsonl, .csv, .zip and .txt files are read",
      );
      expect(cells(skipped)).toEqual([
        "Skipped",
        "3.0 MiB",
        formatDate("2026-11-21T10:00:00Z"),
        "—",
      ]);
      expect(within(skipped).queryByRole("link")).toBeNull();
      expect(name(purged)).toBe("Name removed by retention");
      expect(
        within(purged).getByRole("link", {
          name: "Open batch for a file whose name retention removed",
        }),
      ).toHaveAttribute("href", "/batches/b4");
    });

    it("loads more from the cursor: a page of skipped files hides no earlier failure", async () => {
      mocks.listFiles
        .mockResolvedValueOnce(
          filesPage(
            [file({ id: "f9", name: "song.mp3", status: "skipped" })],
            "cursor-2",
          ),
        )
        .mockResolvedValueOnce(
          filesPage([file({ id: "f2", name: "broken.csv", status: "failed" })]),
        );
      const user = userEvent.setup();
      renderSetting();
      expect(await fileRows()).toHaveLength(1);

      await user.click(screen.getByRole("button", { name: "Load more" }));

      await vi.waitFor(async () => expect(await fileRows()).toHaveLength(2));
      expect(mocks.listFiles).toHaveBeenLastCalledWith({
        query: { limit: INBOX_FILES_PAGE_SIZE },
        pageParam: "cursor-2",
      });
      expect(
        screen.getByRole("rowheader", { name: "broken.csv" }),
      ).toBeVisible();
      expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    });

    it("draws the statuses in neutral tones: the decision colours belong to decision pills", async () => {
      renderSetting();
      await fileRows();

      for (const badge of screen.getAllByTestId("inbox-file-status")) {
        expect(badge.className).not.toMatch(/emerald|red-|amber/);
      }
    });

    it("says when no scan has found a file yet", async () => {
      mocks.listFiles.mockResolvedValue(filesPage([]));
      renderSetting();

      expect(
        await screen.findByText("No scan has found a file yet."),
      ).toBeInTheDocument();
    });

    it("shows that the list is loading", () => {
      mocks.listFiles.mockReturnValue(new Promise(() => {}));
      renderSetting();

      expect(screen.getByTestId("inbox-files-loading")).toBeInTheDocument();
      expect(screen.queryByTestId("inbox-files")).toBeNull();
    });

    it("alerts why the list could not be read", async () => {
      mocks.listFiles.mockRejectedValue(
        problem("rate_limited", "Too many requests; try again in a minute"),
      );
      renderSetting();

      expect(await screen.findByRole("alert")).toHaveTextContent(
        "Too many requests; try again in a minute",
      );
      expect(screen.queryByTestId("inbox-files-loading")).toBeNull();
    });
  });

  describe("the prefix", () => {
    it("copies the prefix, says so for a few seconds, and says when it could not", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      // user-event stands a clipboard in for the browser's.
      const user = userEvent.setup({
        advanceTimers: (ms) => vi.advanceTimersByTime(ms),
      });
      const writeText = vi.spyOn(navigator.clipboard, "writeText");
      renderSetting();

      await user.click(screen.getByRole("button", { name: "Copy" }));

      expect(writeText).toHaveBeenCalledWith(PREFIX);
      expect(await screen.findByText("Copied.")).toBeInTheDocument();
      await act(() => vi.advanceTimersByTimeAsync(COPIED_NOTICE_MS));
      expect(screen.queryByText("Copied.")).toBeNull();

      writeText.mockRejectedValueOnce(new Error("Denied"));
      await user.click(screen.getByRole("button", { name: "Copy" }));

      const failed = await screen.findByText(
        "Could not copy: select the prefix instead.",
      );
      await act(() => vi.advanceTimersByTimeAsync(COPIED_NOTICE_MS));
      expect(failed).toBeInTheDocument();
    });
  });
});
