import type { DecisionOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { STALE_AFTER } from "@/lib/api/invalidate";
import { formatDate } from "@/lib/format";

const fetchVersions = vi.fn();
const recompute = vi.fn();
// Read only for a member who may recompute: the campaign's window policy and the pair's status.
const fetchCampaign = vi.fn();
const fetchStatuses = vi.fn();
// The real key helper stays: the history is cached under the decisions list's key.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    decisionsListOptions: (
      options: Parameters<typeof actual.decisionsListQueryKey>[0],
    ) => ({
      queryKey: actual.decisionsListQueryKey(options),
      queryFn: () => fetchVersions(options?.query),
    }),
    decisionsRecomputeMutation: () => ({
      mutationFn: (options: unknown) => recompute(options),
    }),
    campaignsGetOptions: (
      options: Parameters<typeof actual.campaignsGetQueryKey>[0],
    ) => ({
      queryKey: actual.campaignsGetQueryKey(options),
      queryFn: () => fetchCampaign(options.path),
    }),
    customerStatusListOptions: (
      options: Parameters<typeof actual.customerStatusListQueryKey>[0],
    ) => ({
      queryKey: actual.customerStatusListQueryKey(options),
      queryFn: () => fetchStatuses(options?.query),
    }),
  };
});

import { statusRow } from "@/test/status";
import {
  DecisionHistory,
  HISTORY_LIMIT,
  pairCurrent,
  replacedBy,
  sourceLabel,
  supersedesText,
} from "./decision-history";

function version(
  id: string,
  n: number,
  overrides: Partial<DecisionOut> = {},
): DecisionOut {
  return {
    id,
    customer: {
      id: "u1",
      mid: "MID-000001",
      full_name: "Asha",
      merged_into_mid: null,
    },
    campaign_id: "c1",
    window_id: "default",
    version: n,
    status: "DECIDED",
    engine_resolution: "Interested",
    to_stop: false,
    aggregate_score: 0.8,
    policy_id: "p1",
    policy_version: 1,
    reason: `reason ${n}`,
    source: "engine",
    author_display: "Engine",
    supersedes_id: null,
    inputs: [],
    window_start: null,
    window_end: null,
    missing_channels: [],
    fusion: null,
    review_reason: "",
    created_at: `2026-10-${20 + n}T10:00:00Z`,
    ...overrides,
  };
}

function renderHistory(canManage = false): QueryClient {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <DecisionHistory
        customerMid="MID-000001"
        campaignId="c1"
        canManage={canManage}
      />
    </QueryClientProvider>,
  );
  return client;
}

describe("DecisionHistory", () => {
  beforeEach(() => {
    fetchVersions.mockReset();
    recompute.mockReset();
  });

  it("lists the pair's versions newest first with verdict, source, reason, policy and time", async () => {
    fetchVersions.mockResolvedValue({
      success: true,
      data: {
        items: [
          version("d2", 2, {
            status: "DECIDED",
            engine_resolution: "Not interested",
            to_stop: true,
            policy_version: 2,
          }),
          version("d1", 1, {
            status: "REQUIRES_REVIEW",
            engine_resolution: null,
            to_stop: null,
          }),
        ],
        next_cursor: null,
      },
    });
    renderHistory();

    const list = await screen.findByTestId("decision-history");
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map((row) => row.getAttribute("data-version"))).toEqual([
      "2",
      "1",
    ]);
    expect(rows[0]).toHaveTextContent("v2");
    expect(
      within(rows[0]).getByTestId("history-decision-pill"),
    ).toHaveAttribute("data-tone", "stop");
    expect(within(rows[0]).getByTestId("decision-source")).toHaveTextContent(
      "Engine",
    );
    expect(rows[0]).toHaveTextContent("reason 2");
    expect(rows[0]).toHaveTextContent("policy v2");
    expect(rows[0]).toHaveTextContent(formatDate("2026-10-22T10:00:00Z"));
    expect(
      within(rows[1]).getByTestId("history-decision-pill"),
    ).toHaveAttribute("data-tone", "review");
    // The page's own customer is not repeated on every row.
    expect(rows[0]).not.toHaveTextContent("MID-000001");
    expect(fetchVersions).toHaveBeenCalledWith({
      customer: "MID-000001",
      campaign_id: "c1",
      limit: HISTORY_LIMIT,
    });
    expect(
      screen.queryByText(/only the latest .* versions/i),
    ).not.toBeInTheDocument();
  });

  it("names a human verdict's author and a merged customer's version by its MID", async () => {
    fetchVersions.mockResolvedValue({
      success: true,
      data: {
        items: [
          version("d3", 3, {
            source: "override",
            author_display: "reviewer@lab.test",
            supersedes_id: "d2",
          }),
          version("d9", 1, {
            customer: {
              id: "u2",
              mid: "MID-000002",
              full_name: "Asha K",
              merged_into_mid: null,
            },
            source: "review",
            author_display: "reviewer@lab.test",
            supersedes_id: "d8",
          }),
        ],
        next_cursor: "older",
      },
    });
    renderHistory();

    const rows = within(
      await screen.findByTestId("decision-history"),
    ).getAllByRole("listitem");
    expect(within(rows[0]).getByTestId("decision-source")).toHaveTextContent(
      "Overridden",
    );
    expect(rows[0]).toHaveTextContent("reviewer@lab.test");
    expect(within(rows[1]).getByTestId("decision-source")).toHaveTextContent(
      "Reviewed",
    );
    expect(rows[1]).toHaveTextContent("MID-000002");
    expect(
      screen.getByText(`Only the latest ${HISTORY_LIMIT} versions are shown.`),
    ).toBeInTheDocument();
  });

  it("lists each windowed version's window, its inputs by channel, its missing channels and the version it supersedes", async () => {
    const october = {
      window_id: "2026-10",
      window_start: "2026-10-01T00:00:00Z",
      window_end: "2026-11-01T00:00:00Z",
      fusion: "average",
    };
    fetchVersions.mockResolvedValue({
      success: true,
      data: {
        items: [
          version("d2", 2, {
            ...october,
            supersedes_id: "d1",
            missing_channels: ["form"],
            inputs: [
              {
                assessment_id: "a1",
                communication_id: "k1",
                channel: "call",
                score_used: 0.62,
                score_kind: "raw",
                review_reason: "",
                weight_used: 0.5,
                availability: "present",
              },
              {
                assessment_id: "a2",
                communication_id: "k2",
                channel: "email",
                score_used: 0.81,
                score_kind: "calibrated",
                review_reason: "",
                weight_used: 0.5,
                availability: "present",
              },
              {
                assessment_id: "a0",
                communication_id: "k0",
                channel: "email",
                score_used: 0,
                score_kind: "raw",
                review_reason: "",
                weight_used: 0,
                availability: "no_signal",
              },
            ],
          }),
          version("d1", 1, {
            ...october,
            inputs: [
              {
                assessment_id: "a1",
                communication_id: "k1",
                channel: "call",
                score_used: 0.62,
                score_kind: "raw",
                review_reason: "",
                weight_used: 1,
                availability: "present",
              },
            ],
          }),
          // A version from before the campaign fused: window `default`.
          version("d0", 3, {
            created_at: "2026-09-20T10:00:00Z",
            supersedes_id: "older",
          }),
        ],
        next_cursor: null,
      },
    });
    renderHistory();

    // The version rows, not the input lines inside them.
    const rows = within(await screen.findByTestId("decision-history"))
      .getAllByRole("listitem")
      .filter((row) => row.hasAttribute("data-version"));
    expect(rows.map((row) => row.getAttribute("data-window"))).toEqual([
      "2026-10",
      "2026-10",
      "default",
    ]);
    expect(within(rows[0]).getByTestId("history-window")).toHaveTextContent(
      "October 2026 · fused by average · missing Feedback form",
    );
    expect(within(rows[0]).getByTestId("history-supersedes")).toHaveTextContent(
      "Supersedes version 1",
    );
    const inputs = within(rows[0]).getAllByTestId("decision-input");
    expect(inputs.map((i) => i.textContent)).toEqual([
      "Call0.62 rawshare 0.50 · counted",
      "Email0.81 calibratedshare 0.50 · counted",
      "Email0.00 rawshare 0 · not counted: a bare reply, no signal",
    ]);
    expect(within(rows[1]).getByTestId("history-window")).toHaveTextContent(
      "October 2026 · fused by average",
    );
    expect(within(rows[1]).queryByTestId("history-supersedes")).toBeNull();
    // Beside a windowed version, a per-communication one names its window too.
    expect(within(rows[2]).getByTestId("history-window")).toHaveTextContent(
      "Per communication",
    );
    expect(within(rows[2]).getByTestId("history-supersedes")).toHaveTextContent(
      "Supersedes an older version",
    );
  });

  it("names no window in a campaign that never fused", async () => {
    fetchVersions.mockResolvedValue({
      success: true,
      data: { items: [version("d1", 1)], next_cursor: null },
    });
    renderHistory();

    await screen.findByTestId("decision-history");
    expect(screen.queryByTestId("history-window")).toBeNull();
  });

  it("says the superseded version's customer when a merged customer's series wrote it", () => {
    const other = {
      id: "u2",
      mid: "MID-000002",
      full_name: "Asha K",
      merged_into_mid: "MID-000001",
    };
    const listed = [version("d1", 4, { customer: other })];
    expect(
      supersedesText(version("d2", 1, { supersedes_id: "d1" }), listed),
    ).toBe("Supersedes version 4 of MID-000002");
    expect(supersedesText(version("d2", 1), listed)).toBeNull();
  });

  it("finds the pair's current version: the newest window, default last, then the newest version", () => {
    const october = {
      window_id: "2026-10",
      window_start: "2026-10-01T00:00:00Z",
      window_end: "2026-11-01T00:00:00Z",
    };
    const old = version("d0", 5, { created_at: "2026-11-05T10:00:00Z" });
    const v1 = version("d1", 1, {
      ...october,
      created_at: "2026-10-21T10:00:00Z",
    });
    const v2 = version("d2", 2, {
      ...october,
      supersedes_id: "d1",
      created_at: "2026-10-22T10:00:00Z",
    });
    // A `default` version created later still sorts after every window.
    expect(pairCurrent([old, v2, v1])?.id).toBe("d2");
    expect(pairCurrent([])).toBeNull();
    expect(replacedBy(v1, [old, v2, v1])?.id).toBe("d2");
    expect(replacedBy(old, [old, v2, v1])?.id).toBe("d2");
    expect(replacedBy(v2, [old, v2, v1])).toBeNull();
    // Nothing listed: current as far as the page knows.
    expect(replacedBy(v1, [])).toBeNull();
  });

  it("says when nothing has been decided yet", async () => {
    fetchVersions.mockResolvedValue({
      success: true,
      data: { items: [], next_cursor: null },
    });
    renderHistory();

    expect(
      await screen.findByText("No versions decided yet."),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("decision-history")).not.toBeInTheDocument();
  });

  it("shows the problem when the list cannot be read", async () => {
    fetchVersions.mockRejectedValue(new Error("offline"));
    renderHistory();

    expect(await screen.findByText(/offline/)).toBeInTheDocument();
  });

  it("labels every source, known or not", () => {
    expect(sourceLabel("engine")).toBe("Engine");
    expect(sourceLabel("review")).toBe("Reviewed");
    expect(sourceLabel("override")).toBe("Overridden");
    expect(sourceLabel("batch_rescore")).toBe("Batch Rescore");
  });

  it("labels a version's own review code: a window cut off with no input", async () => {
    fetchVersions.mockResolvedValue({
      success: true,
      data: {
        items: [
          version("d1", 1, {
            window_id: "2026-09",
            window_start: "2026-09-01T00:00:00Z",
            window_end: "2026-10-01T00:00:00Z",
            fusion: "average",
            status: "REQUIRES_REVIEW",
            engine_resolution: null,
            to_stop: null,
            aggregate_score: 0.5,
            review_reason: "no_valid_input",
          }),
        ],
        next_cursor: null,
      },
    });
    renderHistory();

    const reason = await screen.findByTestId("history-review-reason");
    expect(reason).toHaveAttribute("data-reason", "no_valid_input");
    expect(reason).toHaveTextContent(
      "No channel gave a usable score before the cutoff",
    );
    expect(screen.queryByTestId("decision-input")).toBeNull();
  });
});

describe("Recompute on the decision history (slice 4.8)", () => {
  const october = {
    window_id: "2026-10",
    window_start: "2026-10-01T00:00:00Z",
    window_end: "2026-11-01T00:00:00Z",
    fusion: "average",
  };
  const november = {
    window_id: "2026-11",
    window_start: "2026-11-01T00:00:00Z",
    window_end: "2026-12-01T00:00:00Z",
    fusion: "average",
  };
  /** November held by a reviewer's verdict; October's version 2 its window's current one. */
  const LISTED = [
    version("n2", 2, {
      ...november,
      source: "review",
      author_display: "reviewer@lab.test",
      supersedes_id: "n1",
      created_at: "2026-11-21T10:00:00Z",
    }),
    version("n1", 1, {
      ...november,
      status: "REQUIRES_REVIEW",
      engine_resolution: null,
      to_stop: null,
      created_at: "2026-11-20T10:00:00Z",
    }),
    version("o2", 2, {
      ...october,
      supersedes_id: "o1",
      created_at: "2026-10-22T10:00:00Z",
    }),
    version("o1", 1, { ...october, created_at: "2026-10-21T10:00:00Z" }),
  ];
  /** The version a recompute of October's version 2 writes. */
  const WRITTEN = version("o3", 3, {
    ...october,
    status: "DECIDED",
    engine_resolution: "Not interested",
    to_stop: true,
    policy_version: 2,
    supersedes_id: "o2",
    created_at: "2026-11-22T10:00:00Z",
  });

  beforeEach(() => {
    fetchVersions.mockReset();
    recompute.mockReset();
    fetchVersions.mockResolvedValue({
      success: true,
      data: { items: LISTED, next_cursor: null },
    });
    fetchCampaign.mockReset();
    fetchCampaign.mockResolvedValue({
      success: true,
      data: { id: "c1", window_policy: "monthly" },
    });
    fetchStatuses.mockReset();
    fetchStatuses.mockResolvedValue({
      success: true,
      data: {
        items: [statusRow({ id: "s1", status: "interested" })],
        next_cursor: null,
      },
    });
  });

  /** The version rows, by their version id. */
  async function rowOf(window: string, n: number): Promise<HTMLElement> {
    const list = await screen.findByTestId("decision-history");
    const row = list.querySelector<HTMLElement>(
      `li[data-window="${window}"][data-version="${n}"]`,
    );
    if (!row) {
      throw new Error(`no row v${n} of ${window}`);
    }
    return row;
  }

  async function openRecompute() {
    const user = userEvent.setup();
    await user.click(
      within(await rowOf("2026-10", 2)).getByRole("button", {
        name: "Recompute version 2, October 2026",
      }),
    );
    return { user, dialog: await screen.findByTestId("recompute-dialog") };
  }

  it("offers Recompute to catalog.manage only, on a window's current version no verdict holds", async () => {
    renderHistory(true);

    expect(
      within(await rowOf("2026-10", 2)).getByTestId("recompute-button"),
    ).toBeInTheDocument();
    // A verdict holds November; October's version 1 is superseded; November's 1 too.
    for (const [window, n] of [
      ["2026-11", 2],
      ["2026-11", 1],
      ["2026-10", 1],
    ] as const) {
      expect(
        within(await rowOf(window, n)).queryByTestId("recompute-button"),
      ).toBeNull();
    }
    expect(screen.getAllByTestId("recompute-button")).toHaveLength(1);
  });

  it("offers no Recompute to a member who does not manage the catalogue", async () => {
    renderHistory(false);

    await rowOf("2026-10", 2);
    expect(screen.queryByTestId("recompute-button")).toBeNull();
  });

  it("asks first, saying it reads the current policy and the stored scores and scores nothing", async () => {
    renderHistory(true);
    const { user, dialog } = await openRecompute();

    expect(dialog).toHaveTextContent("Recompute version 2?");
    expect(dialog).toHaveTextContent("October 2026");
    expect(dialog).toHaveTextContent("the campaign's current policy version");
    expect(dialog).toHaveTextContent(
      "It reads the scores already stored and scores nothing again",
    );
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    expect(screen.queryByTestId("recompute-dialog")).toBeNull();
    expect(recompute).not.toHaveBeenCalled();
  });

  it("shows the new version once written, and marks what it moved stale", async () => {
    recompute.mockResolvedValue({ success: true, data: WRITTEN });
    const client = renderHistory(true);
    const stale = [...STALE_AFTER.decisionRecomputed, "auditEventsList"].map(
      (id) => [{ _id: id }],
    );
    for (const key of stale) {
      client.setQueryData(key, { seeded: true });
    }
    const { user, dialog } = await openRecompute();
    fetchVersions.mockResolvedValue({
      success: true,
      data: { items: [WRITTEN, ...LISTED], next_cursor: null },
    });
    await user.click(within(dialog).getByRole("button", { name: "Recompute" }));

    const result = await screen.findByTestId("recompute-result");
    expect(recompute).toHaveBeenCalledWith(
      expect.objectContaining({ path: { decision_id: "o2" } }),
    );
    expect(result).toHaveTextContent(
      "Recomputed as version 3, October 2026, under policy v2:",
    );
    expect(within(result).getByRole("link")).toHaveAttribute(
      "href",
      "#decision-o3",
    );
    expect(within(result).getByTestId("recompute-result-pill")).toHaveAttribute(
      "data-tone",
      "stop",
    );
    await vi.waitFor(() =>
      expect(screen.queryByTestId("recompute-dialog")).toBeNull(),
    );
    // The history is read again: the new version joins it, and is now the one offered.
    expect(await rowOf("2026-10", 3)).toBeInTheDocument();
    expect(
      within(await rowOf("2026-10", 2)).queryByTestId("recompute-button"),
    ).toBeNull();
    for (const key of stale) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
    expect(STALE_AFTER.decisionRecomputed).toEqual(
      expect.arrayContaining([
        "decisionsList",
        "communicationsGet",
        "dashboardSummary",
        "reviewsQueueDecisions",
        "customerStatusList",
      ]),
    );
  });

  it("says a 409 no_change as news, not a failure, and reads nothing again", async () => {
    recompute.mockRejectedValue({
      success: false,
      error: { code: "no_change", title: "No change", detail: "same" },
    });
    renderHistory(true);
    const { user, dialog } = await openRecompute();
    await user.click(within(dialog).getByRole("button", { name: "Recompute" }));

    const notice = await within(dialog).findByText(/^Nothing changed:/);
    expect(notice).toHaveAttribute("data-tone", "info");
    expect(notice).not.toHaveClass("text-destructive");
    expect(notice).toHaveTextContent(
      "the campaign's current policy and the stored scores give what this version already says",
    );
    // Nothing is stale: the history is not read again.
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(fetchVersions).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["decision_superseded", "This is no longer its window's current version"],
    ["human_verdict_current", "A person's verdict holds this window"],
    ["model_inactive", "names a model that is no longer active"],
    [
      "legacy_decision",
      "decided per communication, before the campaign decided by windows",
    ],
    ["window_waiting", "Its window waits for another channel"],
  ])("explains a 409 %s in the dialog, and reads the history again", async (code, words) => {
    recompute.mockRejectedValue({
      success: false,
      error: { code, title: "Conflict", detail: `refused: ${code}` },
    });
    renderHistory(true);
    const { user, dialog } = await openRecompute();
    expect(fetchVersions).toHaveBeenCalledTimes(1);
    await user.click(within(dialog).getByRole("button", { name: "Recompute" }));

    const notice = await within(dialog).findByTestId("recompute-notice");
    await vi.waitFor(() => expect(notice).toHaveTextContent(words));
    expect(notice).toHaveAttribute("data-tone", "refusal");
    expect(screen.getByTestId("recompute-dialog")).toBeInTheDocument();
    expect(screen.queryByTestId("recompute-result")).toBeNull();
    await vi.waitFor(() => expect(fetchVersions).toHaveBeenCalledTimes(2));
  });

  it("shows the API's own message for a refusal it does not name", async () => {
    recompute.mockRejectedValue({
      success: false,
      error: { code: "rate_limited", title: "Too many", detail: "Slow down" },
    });
    renderHistory(true);
    const { user, dialog } = await openRecompute();
    await user.click(within(dialog).getByRole("button", { name: "Recompute" }));

    expect(
      await within(dialog).findByTestId("recompute-notice"),
    ).toHaveTextContent("Slow down");
  });

  it("offers no Recompute on a per-communication version of a campaign that decides by windows (legacy_decision)", async () => {
    const legacy = version("old", 3, {
      created_at: "2026-09-20T10:00:00Z",
    });
    fetchVersions.mockResolvedValue({
      success: true,
      data: { items: [...LISTED, legacy], next_cursor: null },
    });
    renderHistory(true);

    await rowOf("2026-10", 2);
    await vi.waitFor(() =>
      expect(fetchCampaign).toHaveBeenCalledWith({ campaign_id: "c1" }),
    );
    expect(
      within(await rowOf("default", 3)).queryByTestId("recompute-button"),
    ).toBeNull();
    expect(
      within(await rowOf("2026-10", 2)).getByTestId("recompute-button"),
    ).toBeInTheDocument();
  });

  it("offers Recompute on a per-communication campaign's current version", async () => {
    fetchCampaign.mockResolvedValue({
      success: true,
      data: { id: "c1", window_policy: "per_communication" },
    });
    fetchVersions.mockResolvedValue({
      success: true,
      data: { items: [version("d1", 1)], next_cursor: null },
    });
    renderHistory(true);

    await vi.waitFor(async () =>
      expect(
        within(await rowOf("default", 1)).getByRole("button", {
          name: "Recompute version 1, Per communication",
        }),
      ).toBeInTheDocument(),
    );
  });

  it("offers no Recompute on a version whose series has a waiting window (window_waiting)", async () => {
    const rolling = {
      window_id: "rolling_30d",
      window_start: "2026-05-01T00:00:00Z",
      window_end: "2026-05-30T10:00:00Z",
      fusion: "average",
    };
    fetchCampaign.mockResolvedValue({
      success: true,
      data: { id: "c1", window_policy: "rolling_30d" },
    });
    fetchVersions.mockResolvedValue({
      success: true,
      data: {
        items: [
          version("r1", 1, { ...rolling }),
          version("o1", 1, {
            window_id: "2026-04",
            window_start: "2026-04-01T00:00:00Z",
            window_end: "2026-05-01T00:00:00Z",
            fusion: "average",
            created_at: "2026-04-20T10:00:00Z",
          }),
        ],
        next_cursor: null,
      },
    });
    // The series restarted after a gap: its new window waits for another channel.
    fetchStatuses.mockResolvedValue({
      success: true,
      data: {
        items: [
          statusRow({
            id: "s1",
            status: "awaiting_decision",
            waiting: [
              {
                window_id: "rolling_30d",
                window_start: "2026-08-10T00:00:00Z",
                window_end: "2026-09-09T00:00:00Z",
                cutoff_at: "2026-11-22T11:00:00Z",
              },
            ],
          }),
        ],
        next_cursor: null,
      },
    });
    renderHistory(true);

    await vi.waitFor(() =>
      expect(fetchStatuses).toHaveBeenCalledWith({
        customer: "MID-000001",
        campaign_id: "c1",
      }),
    );
    await vi.waitFor(async () =>
      expect(
        within(await rowOf("rolling_30d", 1)).queryByTestId("recompute-button"),
      ).toBeNull(),
    );
    // Another window's current version, its series not waiting, is still offered.
    expect(
      within(await rowOf("2026-04", 1)).getByTestId("recompute-button"),
    ).toBeInTheDocument();
  });

  it("sends one request for two clicks in the same tick", async () => {
    recompute.mockImplementation(
      () =>
        new Promise((resolve) =>
          setTimeout(() => resolve({ success: true, data: WRITTEN }), 40),
        ),
    );
    renderHistory(true);
    const { dialog } = await openRecompute();
    const confirm = within(dialog).getByRole("button", { name: "Recompute" });
    fireEvent.click(confirm);
    fireEvent.click(confirm);

    expect(await screen.findByTestId("recompute-result")).toBeInTheDocument();
    expect(recompute).toHaveBeenCalledTimes(1);
  });

  it("names the window in the button, as a screen reader hears it", async () => {
    renderHistory(true);

    expect(
      within(await rowOf("2026-10", 2)).getByTestId("recompute-button"),
    ).toHaveAccessibleName("Recompute version 2, October 2026");
  });
});
