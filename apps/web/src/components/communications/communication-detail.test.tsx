import {
  type CommunicationDetailOut,
  campaignsListQueryKey,
  type DecisionInputOut,
  type DecisionOut,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { STALE_AFTER } from "@/lib/api/invalidate";
import { formatCommunicationTime, formatDate } from "@/lib/format";

const DETAIL: CommunicationDetailOut = {
  communication: {
    id: "k1",
    customer: {
      id: "u1",
      mid: "MID-000001",
      full_name: "Asha",
      merged_into_mid: null,
    },
    // every product starts with a campaign called "Default"
    campaign: {
      id: "c1",
      name: "Default",
      product_id: "p1",
      product_name: "Gold Card",
    },
    channel: "call",
    interaction_ref: "",
    event_time: "2026-10-17T00:00:00Z",
    event_date_only: true,
    source: "ui",
    status: "scored",
    error: "",
    text: "Agent: Hello\nCustomer: Yes, send me the details",
    text_chars: 48,
    has_text: true,
    has_raw: true,
    requested_model: "baseline",
    requested_prompt_style: "",
    scored_at: "2026-10-30T10:00:00Z",
    text_purged_at: null,
    masked: false,
    batch_id: null,
    form_rating: null,
    form_max_rating: null,
    email_attachments: null,
    email_quoted_lines: null,
    created_at: "2026-10-30T10:00:00Z",
  },
  assessment: null,
  decision: null,
  waiting: null,
};

const DETAIL_KEY = ["communication"];
const SHADOWS_KEY = ["shadows"];
const getDetail = vi.fn();
// The pair's versions: the history card's query, which the decision card reads too.
const getHistory = vi.fn();
const getShadows = vi.fn();
const getRules = vi.fn();
// The real query-key helpers stay: the cache is seeded with keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  communicationsGetOptions: () => ({
    queryKey: DETAIL_KEY,
    queryFn: () => getDetail(),
  }),
  // The history card's own query; its rows are decision-history.test's concern.
  decisionsListOptions: () => ({
    queryKey: ["decisions", "history"],
    queryFn: () => getHistory(),
  }),
  // The shadow models' rows (ADR-0032); the card's rows are shadow-card.test's concern.
  shadowAssessmentsListOptions: () => ({
    queryKey: SHADOWS_KEY,
    queryFn: () => getShadows(),
  }),
  shadowRulesListOptions: () => ({
    queryKey: ["shadow-rules"],
    queryFn: () => getRules(),
  }),
  // The batch a communication came from; its line is batch-origin.test's concern.
  batchesGetOptions: (options: { path: { batch_id: string } }) => ({
    queryKey: ["batch", options.path.batch_id],
    queryFn: async () => ({
      success: true,
      data: { id: options.path.batch_id, name: "November calls" },
    }),
  }),
}));

import {
  CommunicationDetail,
  POLL_MS,
  SHADOW_FOLLOW_MS,
} from "./communication-detail";
import { SHADOW_POLL_MS } from "./shadow-card";

function withStatus(status: string): { data: CommunicationDetailOut } {
  return {
    data: { ...DETAIL, communication: { ...DETAIL.communication, status } },
  };
}

/** The pair's current version, as the engine decided it. */
const DECIDED: DecisionOut = {
  id: "d1",
  customer: DETAIL.communication.customer,
  campaign_id: "c1",
  window_id: "default",
  version: 1,
  status: "DECIDED",
  engine_resolution: "Interested",
  to_stop: false,
  aggregate_score: 0.8,
  policy_id: "p1",
  policy_version: 1,
  reason: "Interested above the threshold",
  source: "engine",
  author_display: "Engine",
  supersedes_id: null,
  inputs: [],
  window_start: null,
  window_end: null,
  missing_channels: [],
  fusion: null,
  review_reason: "",
  created_at: "2026-10-30T10:00:00Z",
};

function withDecision(decision: DecisionOut | null): {
  data: CommunicationDetailOut;
} {
  return { data: { ...DETAIL, decision } };
}

function wrap(children: ReactNode, client: QueryClient) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** What other screens may have cached: every list an upload leaves stale, and one it does not. */
function seedLists(client: QueryClient) {
  for (const id of STALE_AFTER.ingest) {
    client.setQueryData([{ _id: id, query: { limit: 50 } }], { data: null });
  }
  client.setQueryData(campaignsListQueryKey({ query: {} }), { data: null });
}

function staleIds(client: QueryClient): string[] {
  return client
    .getQueryCache()
    .getAll()
    .filter((query) => query.state.isInvalidated)
    .map((query) => {
      const head = query.queryKey[0];
      return typeof head === "object" && head !== null && "_id" in head
        ? String(head._id)
        : String(head);
    });
}

describe("CommunicationDetail", () => {
  let client: QueryClient;

  beforeEach(() => {
    getDetail.mockReset();
    getDetail.mockResolvedValue(withStatus("scored"));
    getHistory.mockReset();
    getHistory.mockResolvedValue({ data: { items: [], next_cursor: null } });
    getShadows.mockReset();
    getShadows.mockResolvedValue({ success: true, data: [] });
    getRules.mockReset();
    // The campaign shadows one model on every call.
    getRules.mockResolvedValue({
      success: true,
      data: [
        {
          id: "r1",
          campaign_id: "c1",
          model_version: {
            id: "m9",
            name: "demo-tfidf",
            version: "1",
            kind: "linear",
          },
          model_status: "candidate",
          prompt_style: "",
          sample_percent: 100,
          enabled: true,
          created_by: null,
          created_at: "2026-10-30T09:00:00Z",
          stopped_at: null,
        },
      ],
    });
    client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    seedLists(client);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("heads the page with the time, product, campaign and MID", async () => {
    render(wrap(<CommunicationDetail communicationId="k1" />, client));
    await screen.findByTestId("communication-title");
    const when = formatCommunicationTime(DETAIL.communication);
    expect(
      screen.getByText(`${when} · Gold Card · Default · MID-000001`),
    ).toBeInTheDocument();
    // The pair's decision history sits on the page too.
    expect(await screen.findByText("Decision history")).toBeInTheDocument();
    expect(
      await screen.findByText("No versions decided yet."),
    ).toBeInTheDocument();
  });

  it.each([
    ["call", "Call with Asha", "Call transcript"],
    ["email", "Email from Asha", "Email reply"],
    ["form", "Feedback form from Asha", "Feedback form"],
  ])("names a %s by its channel in the heading and on its text card", async (channel, heading, card) => {
    getDetail.mockResolvedValue({
      data: {
        ...DETAIL,
        communication: {
          ...DETAIL.communication,
          channel,
          form_rating: channel === "form" ? 4 : null,
          form_max_rating: channel === "form" ? 5 : null,
          email_attachments: channel === "email" ? 3 : null,
          email_quoted_lines: channel === "email" ? 5 : null,
        },
      },
    });
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("communication-title")).toHaveTextContent(
      heading,
    );
    expect(screen.getByTestId("text-card-title")).toHaveTextContent(card);
    expect(screen.getByTestId("transcript")).toHaveTextContent(
      "Customer: Yes, send me the details",
    );
    // A form's rating and an email's attachments, beside the text.
    if (channel === "form") {
      expect(screen.getByTestId("form-rating")).toHaveTextContent(
        "Rating 4 out of 5",
      );
    } else {
      expect(screen.queryByTestId("form-rating")).toBeNull();
    }
    if (channel === "email") {
      expect(screen.getByTestId("email-attachments")).toHaveTextContent(
        "3 attachments",
      );
      expect(screen.getByTestId("email-quoted-lines")).toHaveTextContent(
        "5 lines of quoted thread or signature left out",
      );
    } else {
      expect(screen.queryByTestId("email-attachments")).toBeNull();
    }
  });

  it("links the batch a communication came from, and none for a single upload", async () => {
    getDetail.mockResolvedValue({
      data: {
        ...DETAIL,
        communication: { ...DETAIL.communication, batch_id: "b1" },
      },
    });
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(
      await screen.findByRole("link", { name: "batch November calls" }),
    ).toHaveAttribute("href", "/batches/b1");
  });

  it("shows no batch for a communication uploaded on its own", async () => {
    render(wrap(<CommunicationDetail communicationId="k1" />, client));
    await screen.findByTestId("communication-title");

    expect(screen.queryByTestId("batch-origin")).toBeNull();
  });

  it.each([
    "scored",
    "failed",
    "skipped",
  ])("marks the lists stale once when polling sees scoring end as %s", async (outcome) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getDetail
      .mockResolvedValueOnce(withStatus("pending"))
      .mockResolvedValue(withStatus(outcome));
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    await screen.findByTestId("scoring-pending");
    expect(staleIds(client)).toEqual([]);

    // The next poll finds scoring over: lists fetched meanwhile show it pending.
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
    await vi.waitFor(() =>
      expect(screen.queryByTestId("scoring-pending")).toBeNull(),
    );
    await vi.waitFor(() =>
      expect(new Set(staleIds(client))).toEqual(new Set(STALE_AFTER.ingest)),
    );

    // Once: polling has stopped, and a later fetch leaves the lists alone.
    seedLists(client);
    await act(() => client.refetchQueries({ queryKey: DETAIL_KEY }));
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS * 2));
    expect(getDetail).toHaveBeenCalledTimes(3);
    expect(staleIds(client)).toEqual([]);
  });

  it("shows the shadow models' rows only to research.manage", async () => {
    const { unmount } = render(
      wrap(<CommunicationDetail communicationId="k1" />, client),
    );
    await screen.findByTestId("communication-title");
    expect(screen.queryByTestId("shadow-card")).toBeNull();
    expect(getShadows).not.toHaveBeenCalled();
    unmount();

    render(
      wrap(<CommunicationDetail communicationId="k1" canResearch />, client),
    );
    expect(await screen.findByTestId("shadow-card")).toBeInTheDocument();
    // Scored long before the page opened: the one rule's row is not coming.
    await vi.waitFor(() =>
      expect(screen.getByTestId("shadow-empty")).toHaveTextContent(
        "No row yet from the campaign's 1 shadow rule: this call was sampled out, or is not yet scored.",
      ),
    );
    expect(getShadows).toHaveBeenCalledTimes(1);
  });

  it("follows the shadow rows for a while after scoring ends, then stops", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getDetail
      .mockResolvedValueOnce(withStatus("pending"))
      .mockResolvedValue(withStatus("scored"));
    render(
      wrap(<CommunicationDetail communicationId="k1" canResearch />, client),
    );

    await screen.findByTestId("scoring-pending");
    await screen.findByTestId("shadow-empty");
    // A pending call has no shadow row yet: nothing is followed.
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS - 100));
    expect(getShadows).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("shadow-empty")).toHaveTextContent(
      "their rows come after the decision",
    );

    await act(() => vi.advanceTimersByTimeAsync(200));
    await vi.waitFor(() =>
      expect(screen.queryByTestId("scoring-pending")).toBeNull(),
    );
    // Shadow models score after the decision commits: the card keeps reading.
    expect(getRules).toHaveBeenCalledTimes(1);
    const during = getShadows.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 2));
    expect(getShadows.mock.calls.length).toBeGreaterThan(during);
    expect(screen.getByTestId("shadow-empty")).toHaveTextContent(
      "their rows come after the decision",
    );

    await act(() => vi.advanceTimersByTimeAsync(SHADOW_FOLLOW_MS));
    const after = getShadows.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 4));
    expect(getShadows.mock.calls.length).toBe(after);
    expect(screen.getByTestId("shadow-empty")).toHaveTextContent(
      "this call was sampled out, or is not yet scored",
    );
  });

  /** The communication as scored `ago` milliseconds before the page opened. */
  function scoredAgo(ago: number): { data: CommunicationDetailOut } {
    return {
      data: {
        ...DETAIL,
        communication: {
          ...DETAIL.communication,
          scored_at: new Date(Date.now() - ago).toISOString(),
        },
      },
    };
  }

  it("follows a call its first read finds scored moments ago, as the scoring form opens it, until the row comes", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getDetail.mockResolvedValue(scoredAgo(2_000));
    const opened = Date.now();
    const row = {
      id: "s1",
      communication_id: "k1",
      primary_id: "a1",
      model_version: {
        id: "m9",
        name: "demo-tfidf",
        version: "1",
        kind: "linear",
      },
      policy_id: "p1",
      prompt_style: "",
      scored_scope: "customer",
      label: "INTERESTED",
      score: 0.71,
      calibrated_score: null,
      score_kind: "raw",
      score_used: 0.71,
      calibration_missing: false,
      guard: "",
      insufficient_signal: false,
      opt_out_detected: false,
      evidence: { schema: 2, cues: [] },
      latency_ms: 4,
      created_at: new Date(opened + 3_000).toISOString(),
    };
    // The shadow worker writes the row 3 s after the page opened.
    getShadows.mockImplementation(async () => ({
      success: true,
      data: Date.now() - opened >= 3_000 ? [row] : [],
    }));
    // The rule started before the call was scored.
    getRules.mockResolvedValue({
      success: true,
      data: [
        {
          id: "r1",
          campaign_id: "c1",
          model_version: row.model_version,
          model_status: "candidate",
          prompt_style: "",
          sample_percent: 100,
          enabled: true,
          created_by: null,
          created_at: new Date(opened - 60_000).toISOString(),
          stopped_at: null,
        },
      ],
    });
    render(
      wrap(<CommunicationDetail communicationId="k1" canResearch />, client),
    );

    expect(await screen.findByTestId("shadow-empty")).toHaveTextContent(
      "their rows come after the decision",
    );
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 3));
    expect(await screen.findByTestId("shadow-row")).toBeInTheDocument();
    const calls = getShadows.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 3));
    expect(getShadows).toHaveBeenCalledTimes(calls);
  });

  it("stops following a call scored on first read no later than 30 s after it was scored", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getDetail.mockResolvedValue(scoredAgo(25_000));
    getRules.mockResolvedValue({
      success: true,
      data: [
        {
          id: "r1",
          campaign_id: "c1",
          model_version: {
            id: "m9",
            name: "demo-tfidf",
            version: "1",
            kind: "linear",
          },
          model_status: "candidate",
          prompt_style: "",
          sample_percent: 50,
          enabled: true,
          created_by: null,
          created_at: new Date(Date.now() - 60_000).toISOString(),
          stopped_at: null,
        },
      ],
    });
    render(
      wrap(<CommunicationDetail communicationId="k1" canResearch />, client),
    );

    await screen.findByTestId("shadow-empty");
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 2));
    expect(getShadows.mock.calls.length).toBeGreaterThan(1);
    // Five seconds were left of the thirty.
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    const after = getShadows.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 4));
    expect(getShadows).toHaveBeenCalledTimes(after);
    expect(screen.getByTestId("shadow-empty")).toHaveTextContent(
      "sampled out, or is not yet scored",
    );
  });

  it.each([
    "failed",
    "skipped",
  ])("never follows a call whose scoring ended %s: it has no shadow row to wait for", async (outcome) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getDetail
      .mockResolvedValueOnce(withStatus("pending"))
      .mockResolvedValue(withStatus(outcome));
    render(
      wrap(<CommunicationDetail communicationId="k1" canResearch />, client),
    );

    await screen.findByTestId("scoring-pending");
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
    await vi.waitFor(() =>
      expect(screen.queryByTestId("scoring-pending")).toBeNull(),
    );
    const calls = getShadows.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(SHADOW_POLL_MS * 4));
    expect(getShadows).toHaveBeenCalledTimes(calls);
  });

  it("leaves the lists alone for a communication scored before it opened", async () => {
    render(wrap(<CommunicationDetail communicationId="k1" />, client));
    await screen.findByTestId("communication-title");

    await act(() => client.refetchQueries({ queryKey: DETAIL_KEY }));

    expect(getDetail).toHaveBeenCalledTimes(2);
    expect(staleIds(client)).toEqual([]);
  });

  /** One input, as the engine writes it. */
  function input(fields: Partial<DecisionInputOut> = {}): DecisionInputOut {
    return {
      assessment_id: "a1",
      communication_id: "k1",
      availability: "present",
      channel: "call",
      score_kind: "raw",
      score_used: 0.62,
      review_reason: "",
      weight_used: 1,
      ...fields,
    };
  }

  /** October's fused decision (ADR-0035): this call and a later email; a form expected, never heard. */
  const FUSED: DecisionOut = {
    ...DECIDED,
    id: "d2",
    window_id: "2026-10",
    window_start: "2026-10-01T00:00:00Z",
    window_end: "2026-11-01T00:00:00Z",
    version: 2,
    supersedes_id: "d1",
    aggregate_score: 0.71,
    fusion: "weighted",
    missing_channels: ["form"],
    inputs: [
      input({ communication_id: "k1", score_used: 0.62, weight_used: 0.4 }),
      input({
        assessment_id: "a2",
        communication_id: "k2",
        channel: "email",
        score_used: 0.77,
        weight_used: 0.6,
      }),
    ],
  };

  it("lists a fused decision's window, every input by channel and the channels it missed", async () => {
    getDetail.mockResolvedValue(withDecision(FUSED));
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("decision-window")).toHaveTextContent(
      "October 2026 · fused by weighted",
    );
    const inputs = screen.getAllByTestId("decision-input");
    expect(inputs.map((row) => row.getAttribute("data-channel"))).toEqual([
      "call",
      "email",
    ]);
    // This call is named, not linked; the email links to its own page.
    expect(inputs[0]).toHaveTextContent(
      "Call0.62 rawshare 0.40 · counted · this communication",
    );
    expect(inputs[0].querySelector("a")).toBeNull();
    expect(inputs[1]).toHaveTextContent("Email0.77 rawshare 0.60 · counted");
    expect(screen.getByRole("link", { name: "Email" })).toHaveAttribute(
      "href",
      "/communications/k2",
    );
    expect(screen.getByTestId("decision-missing")).toHaveTextContent(
      "Feedback form",
    );
    expect(screen.getByTestId("decision-score")).toHaveTextContent(
      "0.71 · the counted inputs' raw scores, weighted by their shares",
    );
    expect(screen.getByTestId("decision-version")).toHaveTextContent(
      "v2 · October 2026",
    );
    expect(screen.queryByTestId("decision-score-read")).toBeNull();
    expect(screen.getByTestId("decision-case-note")).toHaveTextContent(
      "A verdict on this decision labels the case",
    );
    // This call is one of its inputs, and nothing newer is listed.
    expect(screen.queryByTestId("decision-not-input")).toBeNull();
    expect(screen.queryByTestId("decision-superseded")).toBeNull();
  });

  it("names the inputs that contest a held verdict, and says why the window waits again", async () => {
    getDetail.mockResolvedValue(
      withDecision({
        ...FUSED,
        status: "REQUIRES_REVIEW",
        engine_resolution: null,
        to_stop: null,
        inputs: [
          FUSED.inputs[0],
          { ...FUSED.inputs[1], review_reason: "verdict_contested" },
        ],
      }),
    );
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    const inputs = await screen.findAllByTestId("decision-input");
    expect(inputs[0]).not.toHaveTextContent("reviewer's verdict");
    expect(inputs[1]).toHaveTextContent(
      "counted · new since the reviewer's verdict, and disagrees with it",
    );
    expect(screen.getByTestId("decision-review-reason")).toHaveTextContent(
      "New evidence disagrees with the reviewer's verdict for this window",
    );
  });

  it("says no input counted when a window's score is the no-signal 0.5", async () => {
    getDetail.mockResolvedValue(
      withDecision({
        ...FUSED,
        aggregate_score: 0.5,
        inputs: [
          input({
            communication_id: "k1",
            availability: "no_signal",
            weight_used: 0,
          }),
        ],
      }),
    );
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("decision-score")).toHaveTextContent(
      "0.50 · no input counted; 0.50 is the no-signal score",
    );
  });

  it("says a communication that changed nothing in its window is not one of the window's inputs", async () => {
    getDetail.mockResolvedValue(
      withDecision({
        ...FUSED,
        inputs: FUSED.inputs.map((i) => ({
          ...i,
          communication_id: `x-${i.channel}`,
        })),
      }),
    );
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("decision-not-input")).toHaveTextContent(
      "This communication changed nothing in its window; the window's decision is version 2, shown here.",
    );
  });

  it.each([
    [
      "a later version supersedes it",
      {
        id: "d3",
        version: 3,
        supersedes_id: "d2",
        created_at: "2026-10-31T10:00:00Z",
      },
      "version 3, October 2026",
    ],
    [
      "the pair decided in a newer window",
      {
        id: "d7",
        version: 1,
        supersedes_id: null,
        window_id: "2026-11",
        window_start: "2026-11-01T00:00:00Z",
        window_end: "2026-12-01T00:00:00Z",
        created_at: "2026-11-02T10:00:00Z",
      },
      "version 1, November 2026",
    ],
  ])("marks the card superseded when %s, hides the override and links the current one", async (_, newer, named) => {
    getDetail.mockResolvedValue(withDecision(FUSED));
    getHistory.mockResolvedValue({
      data: { items: [{ ...FUSED, ...newer }, FUSED], next_cursor: null },
    });
    render(
      wrap(<CommunicationDetail communicationId="k1" canReview />, client),
    );

    const notice = await screen.findByTestId("decision-superseded");
    expect(notice).toHaveTextContent(
      `Superseded: the pair's current decision is ${named}, in the history below.`,
    );
    expect(within(notice).getByRole("link")).toHaveAttribute(
      "href",
      `#decision-${newer.id}`,
    );
    expect(screen.getByTestId("decision-card")).toHaveAttribute(
      "data-superseded",
      "true",
    );
    expect(
      screen.queryByRole("button", { name: "Override decision" }),
    ).toBeNull();
  });

  it("offers the override on a fused decision while the history lists nothing newer", async () => {
    getDetail.mockResolvedValue(withDecision(FUSED));
    getHistory.mockResolvedValue({
      data: {
        items: [FUSED, { ...FUSED, id: "d1", version: 1 }],
        next_cursor: null,
      },
    });
    render(
      wrap(<CommunicationDetail communicationId="k1" canReview />, client),
    );

    expect(
      await screen.findByRole("button", { name: "Override decision" }),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("decision-superseded")).toBeNull();
  });

  it("offers a research member to add a fused decision's case to a case task (slice 4.9)", async () => {
    getDetail.mockResolvedValue(withDecision(FUSED));
    render(
      wrap(<CommunicationDetail communicationId="k1" canResearch />, client),
    );

    expect(
      await screen.findByRole("button", { name: "Add to a case task" }),
    ).toBeInTheDocument();
  });

  it("offers no case to a member without research, nor on a per-communication decision", async () => {
    getDetail.mockResolvedValue(withDecision(FUSED));
    const { unmount } = render(
      wrap(<CommunicationDetail communicationId="k1" canReview />, client),
    );
    await screen.findByTestId("decision-version");
    expect(
      screen.queryByRole("button", { name: "Add to a case task" }),
    ).toBeNull();
    unmount();

    getDetail.mockResolvedValue(withDecision(DECIDED));
    const fresh = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      wrap(<CommunicationDetail communicationId="k1" canResearch />, fresh),
    );
    expect(await screen.findByTestId("decision-version")).toHaveTextContent(
      "Per communication",
    );
    expect(
      screen.queryByRole("button", { name: "Add to a case task" }),
    ).toBeNull();
  });

  it("shows a per-communication decision's version and window, with no case note", async () => {
    getDetail.mockResolvedValue(
      withDecision({ ...DECIDED, inputs: [input()] }),
    );
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("decision-version")).toHaveTextContent(
      "v1 · Per communication",
    );
    expect(screen.queryByTestId("decision-window")).toBeNull();
    expect(screen.queryByTestId("decision-case-note")).toBeNull();
  });

  it("says until when a window that waits for another channel waits, and what happens then", async () => {
    getDetail.mockResolvedValue({
      data: {
        ...DETAIL,
        waiting: {
          window_id: "2026-09",
          window_start: "2026-09-01T00:00:00Z",
          window_end: "2026-10-01T00:00:00Z",
          cutoff_at: "2026-10-30T11:00:00Z",
        },
      },
    });
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    const card = await screen.findByTestId("decision-card");
    const line = within(card).getByTestId("waiting-line");
    expect(within(line).getByTestId("waiting-until")).toHaveTextContent(
      "Waiting for another channel until 30 Oct 2026, 11:00 UTC",
    );
    expect(line.querySelector("time")).toHaveAttribute(
      "dateTime",
      "2026-10-30T11:00:00Z",
    );
    expect(within(line).getByTestId("waiting-note")).toHaveTextContent(
      "September 2026. The policy needs more channels with a usable score than this window has. At the cutoff it decides with what it has",
    );
    expect(within(line).getByTestId("waiting-note")).toHaveTextContent(
      "an opt-out never waits",
    );
    expect(within(card).getByTestId("no-decision")).toHaveTextContent(
      "No decision yet: its window waits.",
    );
  });

  /** The communication's own window, waiting for a second channel. */
  const SEPTEMBER_WAITS = {
    window_id: "2026-09",
    window_start: "2026-09-01T00:00:00Z",
    window_end: "2026-10-01T00:00:00Z",
    cutoff_at: "2026-10-30T11:00:00Z",
  };

  /** The heading's pill: the decision's, or why there is none yet. */
  async function headerPill(): Promise<HTMLElement> {
    const heading = await screen.findByRole("heading", { level: 1 });
    return within(heading).getByTestId("decision-pill");
  }

  it.each([
    ["queued", "pending", null, "Scoring…"],
    [
      "scored, its window waiting",
      "scored",
      SEPTEMBER_WAITS,
      "Waiting for another channel",
    ],
    [
      "failed, its window waiting",
      "failed",
      SEPTEMBER_WAITS,
      "Waiting for another channel",
    ],
    ["scored, with nothing decided", "scored", null, "No decision"],
    ["failed, with nothing decided", "failed", null, "No decision"],
    ["skipped, with nothing decided", "skipped", null, "No decision"],
  ])("says in the heading why a communication %s has no decision", async (_case, status, waiting, words) => {
    getDetail.mockResolvedValue({
      data: {
        ...DETAIL,
        communication: { ...DETAIL.communication, status },
        waiting,
      },
    });
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    const pill = await headerPill();
    expect(pill).toHaveTextContent(words);
    // Neutral: the decision colours belong to decisions.
    expect(pill).toHaveAttribute("data-tone", "pending");
  });

  it("shows a failed communication's window decision in the heading, a cutoff's review with no input", async () => {
    getDetail.mockResolvedValue({
      data: {
        ...DETAIL,
        communication: {
          ...DETAIL.communication,
          status: "failed",
          error: "ScorerError",
        },
        decision: {
          ...FUSED,
          window_id: "2026-09",
          window_start: "2026-09-01T00:00:00Z",
          window_end: "2026-10-01T00:00:00Z",
          status: "REQUIRES_REVIEW",
          engine_resolution: null,
          to_stop: null,
          aggregate_score: 0.5,
          inputs: [],
          missing_channels: [],
          review_reason: "no_valid_input",
        },
      },
    });
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    const pill = await headerPill();
    expect(pill).toHaveTextContent("Needs review");
    expect(pill).toHaveAttribute("data-tone", "review");
    expect(screen.getByTestId("decision-version")).toHaveTextContent(
      "v2 · September 2026",
    );
    // A verdict on it keeps no labelled example: there is no scored text.
    expect(screen.getByTestId("decision-case-note")).toHaveTextContent(
      "No labelled example is kept: there is no scored text to attach it to; the verdict is recorded on the review.",
    );
  });

  it("shows a rolling series' older version as the previous window's while its new window waits", async () => {
    const older: DecisionOut = {
      ...FUSED,
      id: "v1",
      version: 1,
      window_id: "rolling_30d",
      window_start: "2026-05-01T00:00:00Z",
      window_end: "2026-05-30T10:00:00Z",
      missing_channels: [],
      // Another communication's: this one opened the series' new window.
      inputs: [input({ communication_id: "k-old", assessment_id: "a-old" })],
    };
    getDetail.mockResolvedValue({
      data: {
        ...DETAIL,
        decision: older,
        waiting: {
          window_id: "rolling_30d",
          window_start: "2026-08-10T00:00:00Z",
          window_end: "2026-09-09T00:00:00Z",
          cutoff_at: "2026-10-30T11:00:00Z",
        },
      },
    });
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(
      await screen.findByTestId("decision-previous-window"),
    ).toHaveTextContent(
      "This communication's window has no decision yet. Shown here is the previous window's, version 1: 30 days to 30 May 2026, 10:00 UTC (1 May 2026, 00:00 UTC to 30 May 2026, 10:00 UTC).",
    );
    expect(screen.getByTestId("decision-version")).toHaveTextContent(
      "v1 · previous window: 30 days to 30 May 2026, 10:00 UTC",
    );
    // It is not this communication's window, so it did not "change nothing" there.
    expect(screen.queryByTestId("decision-not-input")).toBeNull();
    expect(screen.getByTestId("waiting-until")).toHaveTextContent(
      "Waiting for another channel until 30 Oct 2026, 11:00 UTC",
    );
  });

  it("shows no waiting line once the window is decided", async () => {
    getDetail.mockResolvedValue(withDecision(FUSED));
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    await screen.findByTestId("decision-window");
    expect(screen.queryByTestId("waiting-line")).toBeNull();
  });

  it("says a window cut off with no valid input read none, and why it waits for a person", async () => {
    getDetail.mockResolvedValue(
      withDecision({
        ...FUSED,
        status: "REQUIRES_REVIEW",
        engine_resolution: null,
        to_stop: null,
        aggregate_score: 0.5,
        inputs: [],
        missing_channels: [],
        review_reason: "no_valid_input",
      }),
    );
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("decision-no-inputs")).toHaveTextContent(
      "None: no channel gave a usable score before the cutoff",
    );
    expect(screen.getByTestId("decision-review-reason")).toHaveTextContent(
      "No channel gave a usable score before the cutoff",
    );
    expect(screen.getByTestId("decision-score")).toHaveTextContent(
      "0.50 · no input counted; 0.50 is the no-signal score",
    );
  });

  it("says a pending communication has no decision yet", async () => {
    getDetail.mockResolvedValue(withStatus("pending"));
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("no-decision")).toHaveTextContent(
      "No decision yet.",
    );
  });

  it("shows the calibrated score the band read, and the aggregate on the raw scale", async () => {
    getDetail.mockResolvedValue(
      withDecision({
        ...DECIDED,
        aggregate_score: 0.62,
        inputs: [input({ score_kind: "calibrated", score_used: 0.81 })],
      }),
    );
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("decision-score-read")).toHaveTextContent(
      "0.81 calibrated",
    );
    expect(screen.getByTestId("decision-score")).toHaveTextContent(
      "0.62 · the model's raw scale",
    );
    expect(screen.queryByTestId("decision-review-reason")).toBeNull();
  });

  it("shows a raw score read once, with no separate raw line", async () => {
    getDetail.mockResolvedValue(
      withDecision({ ...DECIDED, aggregate_score: 0.62, inputs: [input()] }),
    );
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("decision-score-read")).toHaveTextContent(
      "0.62 raw",
    );
    expect(screen.queryByTestId("decision-score")).toBeNull();
  });

  it("says in words why a call went to review when its model had no calibration", async () => {
    getDetail.mockResolvedValue(
      withDecision({
        ...DECIDED,
        status: "NEEDS_REVIEW",
        aggregate_score: 0.62,
        inputs: [input({ review_reason: "calibration_missing" })],
      }),
    );
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(
      await screen.findByTestId("decision-review-reason"),
    ).toHaveTextContent(
      "The policy reads calibrated scores, but the model version that scored this call is not the policy's model",
    );
    expect(screen.getByTestId("decision-score-read")).toHaveTextContent(
      "0.62 raw",
    );
  });

  it("words a missing calibration for the style the request named, and says the model's label decided nothing", async () => {
    getDetail.mockResolvedValue(
      withDecision({
        ...DECIDED,
        status: "NEEDS_REVIEW",
        engine_resolution: null,
        inputs: [input({ review_reason: "calibration_missing_for_style" })],
      }),
    );
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    const why = await screen.findByTestId("decision-review-reason");
    expect(why).toHaveTextContent(
      "its own model scored this call, but with a prompt style the request named",
    );
    expect(why).toHaveTextContent(
      "The assessment shows the model's own label, from its raw score; it decided nothing.",
    );
    expect(screen.getByTestId("decision-resolution")).toHaveTextContent(
      "Needs review",
    );
  });

  it("shows a decision without inputs by its aggregate alone", async () => {
    getDetail.mockResolvedValue(withDecision(DECIDED));
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("decision-score")).toHaveTextContent(
      "0.80 · the model's raw scale",
    );
    expect(screen.queryByTestId("decision-score-read")).toBeNull();
  });

  it("offers a member who may decide the override of the decision the page shows", async () => {
    getDetail.mockResolvedValue(withDecision(DECIDED));
    render(
      wrap(<CommunicationDetail communicationId="k1" canReview />, client),
    );

    expect(
      await screen.findByRole("button", { name: "Override decision" }),
    ).toBeInTheDocument();
  });

  it("offers no override to a member who may not decide, nor before there is a decision", async () => {
    getDetail.mockResolvedValue(withDecision(DECIDED));
    const { unmount } = render(
      wrap(<CommunicationDetail communicationId="k1" />, client),
    );
    await screen.findByTestId("communication-title");
    expect(
      screen.queryByRole("button", { name: "Override decision" }),
    ).toBeNull();
    unmount();

    getDetail.mockResolvedValue(withDecision(null));
    render(
      wrap(<CommunicationDetail communicationId="k1" canReview />, client),
    );
    await screen.findByTestId("no-decision");
    expect(
      screen.queryByRole("button", { name: "Override decision" }),
    ).toBeNull();
  });

  it.each([
    ["review", "Reviewed by reviewer@lab.test"],
    ["override", "Overridden by reviewer@lab.test"],
  ])("names who decided a %s version beside its pill", async (source, badge) => {
    getDetail.mockResolvedValue(
      withDecision({
        ...DECIDED,
        version: 2,
        source,
        author_display: "reviewer@lab.test",
        supersedes_id: "d0",
      }),
    );
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("decision-author")).toHaveTextContent(
      badge,
    );
    expect(screen.getByTestId("decision-pill")).toHaveTextContent(
      "Interested — continue",
    );
  });

  it("says where retention removed the transcript, and that it was stored masked", async () => {
    const purgedAt = "2026-11-02T03:30:00Z";
    getDetail.mockResolvedValue({
      data: {
        ...DETAIL,
        communication: {
          ...DETAIL.communication,
          text: null,
          has_text: false,
          has_raw: false,
          text_purged_at: purgedAt,
          masked: true,
        },
      },
    });
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("transcript-purged")).toHaveTextContent(
      `Text removed by retention on ${formatDate(purgedAt)}.`,
    );
    expect(screen.queryByTestId("transcript")).toBeNull();
    expect(screen.getByTestId("transcript-masked")).toHaveTextContent(
      "Identifiers masked",
    );
  });

  it("shows a transcript as stored, without the retention notice or the masked badge", async () => {
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    expect(await screen.findByTestId("transcript")).toHaveTextContent(
      "Customer: Yes, send me the details",
    );
    expect(screen.queryByTestId("transcript-purged")).toBeNull();
    expect(screen.queryByTestId("transcript-masked")).toBeNull();
  });

  it("gives the engine's versions no author badge", async () => {
    getDetail.mockResolvedValue(withDecision(DECIDED));
    render(wrap(<CommunicationDetail communicationId="k1" />, client));

    await screen.findByTestId("communication-title");
    expect(screen.queryByTestId("decision-author")).toBeNull();
  });
});
