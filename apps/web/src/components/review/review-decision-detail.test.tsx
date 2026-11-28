import {
  type AssessmentOut,
  type AssignmentOut,
  type CommunicationDetailOut,
  type CustomerStatusOut,
  customerStatusListQueryKey,
  type DecisionOut,
  type QueueItemOut,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { formatDate } from "@/lib/format";
import { statusRow } from "@/test/status";

const api = vi.hoisted(() => ({
  fetchDecision: vi.fn(),
  fetchCommunication: vi.fn(),
  fetchQueue: vi.fn(),
  fetchStatuses: vi.fn(),
  create: vi.fn(),
  assign: vi.fn(),
  unassign: vi.fn(),
}));
// The real key helpers stay: what the page reads is cached under the keys
// the invalidation reaches.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    decisionsGetOptions: (
      options: Parameters<typeof actual.decisionsGetQueryKey>[0],
    ) => ({
      queryKey: actual.decisionsGetQueryKey(options),
      queryFn: () => api.fetchDecision(options.path),
    }),
    communicationsGetOptions: (
      options: Parameters<typeof actual.communicationsGetQueryKey>[0],
    ) => ({
      queryKey: actual.communicationsGetQueryKey(options),
      queryFn: () => api.fetchCommunication(options.path),
    }),
    reviewsQueueDecisionsOptions: (
      options: Parameters<typeof actual.reviewsQueueDecisionsQueryKey>[0],
    ) => ({
      queryKey: actual.reviewsQueueDecisionsQueryKey(options),
      queryFn: () => api.fetchQueue(options?.query),
    }),
    customerStatusListOptions: (
      options: Parameters<typeof actual.customerStatusListQueryKey>[0],
    ) => ({
      queryKey: actual.customerStatusListQueryKey(options),
      queryFn: () => api.fetchStatuses(options?.query),
    }),
    // The history card's own query; its rows are decision-history.test's concern.
    decisionsListOptions: (
      options: Parameters<typeof actual.decisionsListQueryKey>[0],
    ) => ({
      queryKey: actual.decisionsListQueryKey(options),
      queryFn: async () => ({ data: { items: [], next_cursor: null } }),
    }),
    reviewsCreateMutation: () => ({
      mutationFn: (options: unknown) => api.create(options),
    }),
    reviewsAssignMutation: () => ({
      mutationFn: (options: unknown) => api.assign(options),
    }),
    reviewsUnassignMutation: () => ({
      mutationFn: (options: unknown) => api.unassign(options),
    }),
  };
});

import {
  QUEUE_LOOKUP_LIMIT,
  ReviewDecisionDetail,
} from "./review-decision-detail";

const HOUR = 3_600_000;
const CUSTOMER = {
  id: "u1",
  mid: "MID-000001",
  full_name: "Asha Rao",
  merged_into_mid: null,
};

const IN_REVIEW: DecisionOut = {
  id: "d1",
  customer: CUSTOMER,
  campaign_id: "c1",
  window_id: "default",
  version: 1,
  status: "REQUIRES_REVIEW",
  engine_resolution: null,
  to_stop: null,
  aggregate_score: 0.5,
  policy_id: "p1",
  policy_version: 1,
  reason: "Bare reply: abstained",
  source: "engine",
  author_display: "Engine",
  supersedes_id: null,
  inputs: [],
  window_start: null,
  window_end: null,
  missing_channels: [],
  fusion: null,
  review_reason: "",
  created_at: "2026-11-01T08:00:00Z",
};

const CAMPAIGN = {
  id: "c1",
  name: "Default",
  product_id: "p1",
  product_name: "Gold Card",
};

const MINE: AssignmentOut = {
  id: "as1",
  subject_kind: "decision",
  customer_id: "u1",
  campaign_id: "c1",
  window_id: "default",
  conflict_id: null,
  assignee_id: "m-1",
  assignee_display: "reviewer@lab.test",
  assigned_by_id: "m-1",
  created_at: "2026-11-01T09:00:00Z",
};

function queueItem(
  decision: Partial<QueueItemOut["decision"]> = {},
  overrides: Partial<QueueItemOut> = {},
): QueueItemOut {
  // Off the hour, so a test that runs a few milliseconds long reads the same spans.
  const entered = Date.now() - 2 * HOUR - 20 * 60_000;
  return {
    decision: {
      ...IN_REVIEW,
      decided_customer_id: "u1",
      created_at: new Date(entered).toISOString(),
      ...decision,
    },
    campaign: CAMPAIGN,
    communication_id: "k1",
    assessment: {
      id: "a1",
      label: "UNCERTAIN",
      score: 0.5,
      guard: "bare_reply",
    },
    entered_at: new Date(entered).toISOString(),
    due_at: new Date(entered + 48 * HOUR).toISOString(),
    overdue: false,
    review_reason: "",
    assignment: null,
    ...overrides,
  };
}

/** The model's assessment of the call: the bare-reply guard abstained. */
const ASSESSMENT: AssessmentOut = {
  id: "a1",
  communication_id: "k1",
  created_at: "2026-11-01T08:00:00Z",
  evidence: {
    verdict: "Bare yes/no only - not enough signal to judge intent.",
    guard: "bare_reply",
  },
  guard: "bare_reply",
  insufficient_signal: true,
  label: "UNCERTAIN",
  latency_ms: 3,
  model_version: {
    id: "mv1",
    kind: "baseline",
    name: "baseline",
    version: "1.0",
  },
  opt_out_detected: false,
  policy_id: "p1",
  prompt_style: "",
  score: 0.5,
  calibrated_score: null,
  scored_scope: "customer",
};

const DETAIL: CommunicationDetailOut = {
  communication: {
    id: "k1",
    customer: CUSTOMER,
    campaign: CAMPAIGN,
    channel: "call",
    interaction_ref: "",
    event_time: "2026-11-01T00:00:00Z",
    event_date_only: true,
    source: "ui",
    status: "scored",
    error: "",
    text: "Agent: Shall I send the details?\nCustomer: Yes.",
    text_chars: 48,
    has_text: true,
    has_raw: true,
    requested_model: "baseline",
    requested_prompt_style: "",
    scored_at: "2026-11-01T08:00:00Z",
    text_purged_at: null,
    masked: false,
    batch_id: null,
    form_rating: null,
    form_max_rating: null,
    email_attachments: null,
    email_quoted_lines: null,
    created_at: "2026-11-01T08:00:00Z",
  },
  assessment: ASSESSMENT,
  decision: IN_REVIEW,
  waiting: null,
};

/** The same call after the retention purge: stored masked, its text and quotes gone. */
const PURGED_AT = "2026-11-02T03:30:00Z";
const PURGED: CommunicationDetailOut = {
  ...DETAIL,
  communication: {
    ...DETAIL.communication,
    text: null,
    has_text: false,
    has_raw: false,
    text_purged_at: PURGED_AT,
    masked: true,
  },
  assessment: {
    ...ASSESSMENT,
    evidence: {
      schema_version: 2,
      verdict: "Interested",
      guard: null,
      cues: [{ cue: "send", speaker: "Customer", quote: "", strong: true }],
      excerpt: "",
      redacted: true,
    },
  },
};

/** The reviewed pair's status: tried four times, reached once, then the call in review. */
const PAIR_IN_REVIEW = statusRow({
  id: "s1",
  status: "needs_review",
  customer: CUSTOMER,
  campaign: CAMPAIGN,
  attempts_total: 4,
  attempts_successful: 1,
  attempts_failed: 3,
  first_contacted_at: "2026-10-31T09:00:00Z",
  last_contacted_at: "2026-10-31T09:30:00Z",
  last_attempt_at: "2026-10-31T10:00:00Z",
  last_outcome: "busy",
  communications_total: 1,
  last_communication_at: "2026-11-01T00:00:00Z",
  last_communication_status: "scored",
  decision_id: "d1",
  decision_version: 1,
  decision_status: "REQUIRES_REVIEW",
  decision_source: "engine",
  aggregate_score: 0.5,
  decided_at: "2026-11-01T08:00:00Z",
  updated_at: "2026-11-01T08:00:00Z",
});

function ok<T>(data: T) {
  return { success: true, data };
}

function statuses(...items: CustomerStatusOut[]) {
  return ok({ items, next_cursor: null });
}

function queue(...items: QueueItemOut[]) {
  return ok({ items, next_cursor: null });
}

function renderDetail({
  communicationId = "k1" as string | null,
  canDecide = true,
} = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <ReviewDecisionDetail
        decisionId="d1"
        communicationId={communicationId}
        membershipId="m-1"
        canDecide={canDecide}
      />
    </QueryClientProvider>,
  );
  return client;
}

describe("ReviewDecisionDetail", () => {
  beforeEach(() => {
    for (const mock of Object.values(api)) {
      mock.mockReset();
    }
    api.fetchDecision.mockResolvedValue(ok(IN_REVIEW));
    api.fetchCommunication.mockResolvedValue(ok(DETAIL));
    api.fetchQueue.mockResolvedValue(queue(queueItem()));
    api.fetchStatuses.mockResolvedValue(statuses());
  });

  it("shows the pair's campaign status: the pill, the attempts and when the customer was last reached", async () => {
    api.fetchStatuses.mockResolvedValue(statuses(PAIR_IN_REVIEW));
    renderDetail();

    const line = await screen.findByTestId("pair-status");
    // The decision's customer, by MID (it covers the merge group), in its campaign.
    expect(api.fetchStatuses).toHaveBeenCalledWith({
      customer: "MID-000001",
      campaign_id: "c1",
    });
    const pill = within(line).getByTestId("status-pill");
    expect(pill).toHaveTextContent("Needs review");
    expect(pill).toHaveAttribute("data-status", "needs_review");
    expect(within(line).getByTestId("pair-status-attempts")).toHaveTextContent(
      "4 attempts, 1 connected",
    );
    const lastContacted = within(line).getByTestId(
      "pair-status-last-contacted",
    );
    expect(lastContacted).toHaveTextContent(formatDate("2026-10-31T09:30:00Z"));
    expect(lastContacted).toHaveAttribute("datetime", "2026-10-31T09:30:00Z");
  });

  it("leaves out when the customer was last reached if no attempt connected", async () => {
    api.fetchStatuses.mockResolvedValue(
      statuses({
        ...PAIR_IN_REVIEW,
        attempts_total: 1,
        attempts_successful: 0,
        attempts_failed: 1,
        first_contacted_at: null,
        last_contacted_at: null,
      }),
    );
    renderDetail();

    const line = await screen.findByTestId("pair-status");
    expect(within(line).getByTestId("pair-status-attempts")).toHaveTextContent(
      "1 attempt, 0 connected",
    );
    expect(within(line).queryByTestId("pair-status-last-contacted")).toBeNull();
    expect(line).not.toHaveTextContent("Last contacted");
  });

  it("shows the API's problem in place of the status line, and the rest of the page", async () => {
    api.fetchStatuses.mockRejectedValue({
      success: false,
      error: {
        code: "rate_limited",
        title: "Too many requests",
        detail: "Too many requests; try again in a minute.",
      },
    });
    renderDetail();

    expect(
      await screen.findByText("Too many requests; try again in a minute."),
    ).toBeVisible();
    expect(screen.queryByTestId("pair-status")).toBeNull();
    expect(await screen.findByTestId("review-form")).toBeInTheDocument();
  });

  it("shows no status line for a pair without a status row", async () => {
    const client = renderDetail();
    const pairStatus = customerStatusListQueryKey({
      query: { customer: "MID-000001", campaign_id: "c1" },
    });

    expect(await screen.findByTestId("review-form")).toBeInTheDocument();
    // Read, and empty: not merely still loading.
    await vi.waitFor(() =>
      expect(client.getQueryState(pairStatus)?.status).toBe("success"),
    );
    expect(screen.queryByTestId("pair-status")).toBeNull();
    expect(screen.queryByTestId("status-pill")).toBeNull();
  });

  it("shows the decision under review, its queue standing, the form, the assessment and the transcript", async () => {
    renderDetail();

    expect(await screen.findByTestId("review-title")).toHaveTextContent(
      "Asha Rao",
    );
    expect(screen.getByTestId("decision-pill")).toHaveTextContent(
      "Needs review",
    );
    expect(await screen.findByTestId("review-form")).toBeInTheDocument();
    const status = screen.getByTestId("review-status");
    expect(within(status).getByTestId("waiting-badge")).toHaveTextContent(
      "2 h",
    );
    expect(within(status).getByTestId("sla-badge")).toHaveTextContent(
      "Due in 45 h",
    );
    expect(within(status).getByTestId("review-assignment")).toHaveTextContent(
      "Unassigned",
    );
    expect(
      screen.getByText("Gold Card · Default · MID-000001 · version 1"),
    ).toBeInTheDocument();
    expect(await screen.findByTestId("assessment-label")).toHaveTextContent(
      "UNCERTAIN",
    );
    expect(screen.getByTestId("evidence")).toHaveTextContent(
      "Bare reply: abstained",
    );
    expect(screen.getByTestId("transcript")).toHaveTextContent(
      "Customer: Yes.",
    );
    expect(screen.getByText("Decision history")).toBeInTheDocument();
    // The queue has no item endpoint: the customer's items are read by MID.
    expect(api.fetchQueue).toHaveBeenCalledWith({
      q: "MID-000001",
      limit: QUEUE_LOOKUP_LIMIT,
    });
    expect(api.fetchCommunication).toHaveBeenCalledWith({
      communication_id: "k1",
    });
  });

  it("says why the item waits: the decision's reason, and no review reason for a bare reply", async () => {
    renderDetail();

    expect(
      await screen.findByTestId("review-decision-reason"),
    ).toHaveTextContent("Bare reply: abstained");
    expect(screen.queryByTestId("review-reason")).toBeNull();
  });

  it.each([
    [
      "calibration_missing",
      "the model version that scored this call is not the policy's model",
    ],
    [
      "calibration_missing_for_style",
      "but with a prompt style the request named, which the model has no calibration for",
    ],
  ])("says in words why the band could not read the score (%s), and that the model's label decided nothing", async (reason, words) => {
    api.fetchQueue.mockResolvedValue(
      queue(queueItem({}, { review_reason: reason })),
    );
    renderDetail();

    const why = await screen.findByTestId("review-reason");
    expect(why).toHaveAttribute("data-reason", reason);
    expect(why).toHaveTextContent(words);
    expect(why).toHaveTextContent(
      "The assessment shows the model's own label, from its raw score; it decided nothing.",
    );
  });

  it("shows a transcript retention removed, stored masked, with the cues named without quotes", async () => {
    api.fetchCommunication.mockResolvedValue(ok(PURGED));
    renderDetail();

    expect(await screen.findByTestId("transcript-purged")).toHaveTextContent(
      `Text removed by retention on ${formatDate(PURGED_AT)}.`,
    );
    expect(screen.queryByTestId("transcript")).toBeNull();
    expect(screen.getByTestId("transcript-masked")).toHaveTextContent(
      "Identifiers masked",
    );
    const evidence = screen.getByTestId("evidence");
    expect(evidence).toHaveTextContent("Customer said · cue “send”");
    expect(within(evidence).getByTestId("evidence-redacted")).toHaveTextContent(
      "Quotes removed by retention.",
    );
    // A purged transcript still takes a verdict.
    expect(await screen.findByTestId("review-form")).toBeInTheDocument();
  });

  it("assigns the item to the signed-in member, then lets them unassign it", async () => {
    api.assign.mockResolvedValue(ok(MINE));
    api.unassign.mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderDetail();
    const assignment = await screen.findByTestId("review-assignment");

    api.fetchQueue.mockResolvedValue(
      queue(queueItem({}, { assignment: MINE })),
    );
    await user.click(
      within(assignment).getByRole("button", { name: "Assign to me" }),
    );

    // The queue is stale after the assignment: the item is read again.
    await vi.waitFor(() =>
      expect(assignment).toHaveTextContent("Assigned to you"),
    );
    expect(api.assign).toHaveBeenCalledWith(
      expect.objectContaining({ body: { decision_id: "d1" } }),
    );
    expect(
      within(assignment).queryByRole("button", { name: "Assign to me" }),
    ).toBeNull();

    api.fetchQueue.mockResolvedValue(queue(queueItem()));
    await user.click(
      within(assignment).getByRole("button", { name: "Unassign" }),
    );
    await vi.waitFor(() => expect(assignment).toHaveTextContent("Unassigned"));
    expect(api.unassign).toHaveBeenCalledWith(
      expect.objectContaining({ path: { assignment_id: "as1" } }),
    );
  });

  it("lets a member take an item assigned to someone else", async () => {
    api.fetchQueue.mockResolvedValue(
      queue(
        queueItem(
          {},
          {
            assignment: {
              ...MINE,
              assignee_id: "m-2",
              assignee_display: "other@lab.test",
            },
          },
        ),
      ),
    );
    renderDetail();

    const assignment = await screen.findByTestId("review-assignment");
    expect(assignment).toHaveTextContent("Assigned to other@lab.test");
    expect(
      within(assignment).getByRole("button", { name: "Assign to me" }),
    ).toBeInTheDocument();
    expect(
      within(assignment).getByRole("button", { name: "Unassign" }),
    ).toBeInTheDocument();
  });

  it("says the transcript is unavailable without the communication, and still offers the verdict", async () => {
    renderDetail({ communicationId: null });

    expect(
      await screen.findByTestId("transcript-unavailable"),
    ).toHaveTextContent(/transcript is unavailable/i);
    expect(await screen.findByTestId("review-form")).toBeInTheDocument();
    expect(screen.getByText("Decision history")).toBeInTheDocument();
    expect(api.fetchCommunication).not.toHaveBeenCalled();
    // The campaign comes from the queue item instead.
    expect(
      screen.getByText("Gold Card · Default · MID-000001 · version 1"),
    ).toBeInTheDocument();
  });

  it("shows the recorded verdict and the way back to the queue", async () => {
    api.create.mockResolvedValue(
      ok({
        id: "r1",
        kind: "decide",
        decision_id: "d1",
        resulting_decision: {
          ...IN_REVIEW,
          id: "d2",
          version: 2,
          status: "DECIDED",
          engine_resolution: "Not interested",
          to_stop: true,
          source: "review",
          author_display: "reviewer@lab.test",
          supersedes_id: "d1",
        },
        conflict_id: null,
        labeled_example_id: "x1",
        reviewer_display: "reviewer@lab.test",
        reviewer_role: "reviewer",
        verdict: "not_interested",
        label: "DISENGAGED",
        note: "",
        created_at: "2026-11-01T10:00:00Z",
      }),
    );
    const user = userEvent.setup();
    renderDetail();
    const form = await screen.findByTestId("review-form");

    // Once decided, the item leaves the queue.
    api.fetchQueue.mockResolvedValue(queue());
    await user.click(
      within(form).getByRole("radio", { name: "Not interested → stop" }),
    );
    await user.click(
      within(form).getByRole("button", { name: "Record verdict" }),
    );

    const result = await screen.findByTestId("review-result");
    expect(result).toHaveTextContent("Verdict recorded as version 2.");
    expect(within(result).getByTestId("review-result-pill")).toHaveTextContent(
      "Not interested — stop",
    );
    expect(
      within(result).getByRole("link", { name: "Back to the queue" }),
    ).toHaveAttribute("href", "/review");
    await vi.waitFor(() =>
      expect(screen.queryByTestId("review-status")).toBeNull(),
    );
    expect(screen.queryByTestId("review-not-queued")).toBeNull();
    // One pill is the page's decision; the result's and the history's have their own ids.
    expect(screen.getAllByTestId("decision-pill")).toHaveLength(1);
  });

  it("reads the queue item, the communication and the pair's status again after a 409 decision_superseded", async () => {
    api.create.mockRejectedValue({
      success: false,
      error: {
        code: "decision_superseded",
        title: "Conflict",
        detail: "The decision is no longer current",
      },
    });
    const user = userEvent.setup();
    renderDetail();
    const form = await screen.findByTestId("review-form");
    await user.click(
      within(form).getByRole("radio", { name: "Interested → continue" }),
    );
    await user.click(
      within(form).getByRole("button", { name: "Record verdict" }),
    );
    const notice = await screen.findByTestId("superseded-notice");
    const reads = {
      queue: api.fetchQueue.mock.calls.length,
      communication: api.fetchCommunication.mock.calls.length,
      status: api.fetchStatuses.mock.calls.length,
    };

    // Someone else decided it: it is no longer in the queue.
    api.fetchQueue.mockResolvedValue(queue());
    await user.click(within(notice).getByRole("button", { name: "Reload" }));

    expect(await screen.findByTestId("review-not-queued")).toHaveTextContent(
      "This decision changed since the queue listed it",
    );
    expect(api.fetchQueue.mock.calls.length).toBeGreaterThan(reads.queue);
    expect(api.fetchCommunication.mock.calls.length).toBeGreaterThan(
      reads.communication,
    );
    await vi.waitFor(() =>
      expect(api.fetchStatuses.mock.calls.length).toBeGreaterThan(reads.status),
    );
  });

  it("links the newer version of the pair when that one waits instead", async () => {
    api.fetchQueue.mockResolvedValue(
      queue(queueItem({ id: "d3", version: 3 }, { communication_id: "k3" })),
    );
    renderDetail();

    const notQueued = await screen.findByTestId("review-not-queued");
    expect(notQueued).toHaveTextContent(
      "A newer version of this decision waits for review.",
    );
    expect(
      within(notQueued).getByRole("link", { name: "Open the newer version" }),
    ).toHaveAttribute("href", "/review/decisions/d3?communication=k3");
    expect(screen.queryByTestId("review-form")).toBeNull();
  });

  /** October's fused decision (ADR-0035): the call (k1) and a later email (k2), in review. */
  const FUSED: DecisionOut = {
    ...IN_REVIEW,
    id: "d1",
    window_id: "2026-10",
    window_start: "2026-10-01T00:00:00Z",
    window_end: "2026-11-01T00:00:00Z",
    version: 2,
    supersedes_id: "d0",
    aggregate_score: 0.55,
    fusion: "average",
    missing_channels: ["form"],
    reason: "Conflicting channels: review",
    inputs: [
      {
        assessment_id: "a1",
        communication_id: "k1",
        channel: "call",
        score_used: 0.5,
        score_kind: "raw",
        review_reason: "",
        weight_used: 0,
        availability: "no_signal",
      },
      {
        assessment_id: "a2",
        communication_id: "k2",
        channel: "email",
        score_used: 0.61,
        score_kind: "raw",
        review_reason: "",
        weight_used: 1,
        availability: "present",
      },
    ],
  };

  const EMAIL: CommunicationDetailOut = {
    ...DETAIL,
    communication: {
      ...DETAIL.communication,
      id: "k2",
      channel: "email",
      text: "Please send me the brochure.",
      event_time: "2026-10-16T09:00:00Z",
      event_date_only: false,
    },
    assessment: {
      ...ASSESSMENT,
      id: "a2",
      communication_id: "k2",
      label: "INTERESTED",
      score: 0.61,
      guard: "",
      insufficient_signal: false,
      evidence: {
        schema_version: 2,
        verdict: "Interested",
        guard: null,
        cues: [
          {
            cue: "send me",
            speaker: "Customer",
            quote: "Please send me the brochure.",
            strong: true,
          },
        ],
        excerpt: "",
        redacted: false,
      },
    },
  };

  it("shows every input of a fused decision with its text and evidence, and says a verdict labels the case", async () => {
    api.fetchDecision.mockResolvedValue(ok(FUSED));
    api.fetchCommunication.mockImplementation(
      async (path: { communication_id: string }) =>
        ok(path.communication_id === "k2" ? EMAIL : DETAIL),
    );
    api.fetchQueue.mockResolvedValue(
      queue(queueItem({ ...FUSED, decided_customer_id: "u1" })),
    );
    renderDetail();

    expect(
      await screen.findByTestId("fused-decision-window"),
    ).toHaveTextContent(
      "October 2026 · fused by average · missing Feedback form",
    );
    expect(screen.getByTestId("review-case-note")).toHaveTextContent(
      "A verdict on this decision labels the case",
    );
    expect(
      screen.getByText(
        "Gold Card · Default · MID-000001 · October 2026 · version 2",
      ),
    ).toBeInTheDocument();
    const inputs = within(screen.getByTestId("fused-inputs")).getAllByTestId(
      "fused-input",
    );
    expect(inputs.map((i) => i.getAttribute("data-channel"))).toEqual([
      "call",
      "email",
    ]);
    expect(
      within(inputs[0]).getByTestId("fused-input-reading"),
    ).toHaveTextContent(
      "0.50 raw · share 0 · not counted: a bare reply, no signal",
    );
    expect(
      await within(inputs[0]).findByTestId("fused-input-text"),
    ).toHaveTextContent("Customer: Yes.");
    expect(within(inputs[0]).getByTestId("evidence")).toHaveTextContent(
      "Bare reply: abstained",
    );
    expect(
      await within(inputs[1]).findByTestId("fused-input-text"),
    ).toHaveTextContent("Please send me the brochure.");
    expect(within(inputs[1]).getByTestId("evidence")).toHaveTextContent(
      "send me",
    );
    expect(
      within(inputs[1]).getByRole("link", { name: "Email" }),
    ).toHaveAttribute("href", "/communications/k2");
    expect(api.fetchCommunication).toHaveBeenCalledWith({
      communication_id: "k2",
    });
    // Every text is in its input: no separate transcript or evidence card.
    expect(screen.queryByTestId("transcript")).toBeNull();
    expect(screen.queryByText("Assessment")).toBeNull();
    expect(await screen.findByTestId("label-scope")).toHaveTextContent(
      "Your reading of the case, every input of the window together",
    );
    expect(screen.getByTestId("fused-decision-score")).toHaveTextContent(
      "0.55",
    );
    expect(screen.getByTestId("fused-decision")).toHaveTextContent(
      "the counted inputs' raw scores, weighted by their shares",
    );
    // The strip's verdict is one text's: the newest input's, beside the fused score.
    const status = await screen.findByTestId("review-status");
    expect(status).toHaveTextContent("Newest input");
    expect(status).not.toHaveTextContent("Model");
    expect(within(status).getByTestId("review-fused-score")).toHaveTextContent(
      "Fused0.55",
    );
  });

  it("reviews a window cut off with no valid input: no communication, no assessment, no input (slice 4.8)", async () => {
    const cutOff: DecisionOut = {
      ...FUSED,
      window_id: "2026-09",
      window_start: "2026-09-01T00:00:00Z",
      window_end: "2026-10-01T00:00:00Z",
      missing_channels: [],
      inputs: [],
      aggregate_score: 0.5,
      reason: "No valid channel assessment",
      review_reason: "no_valid_input",
    };
    api.fetchDecision.mockResolvedValue(ok(cutOff));
    api.fetchQueue.mockResolvedValue(
      queue(
        queueItem(
          { ...cutOff, decided_customer_id: "u1" },
          {
            communication_id: null,
            assessment: null,
            review_reason: "no_valid_input",
          },
        ),
      ),
    );
    renderDetail({ communicationId: null });

    expect(await screen.findByTestId("review-reason")).toHaveTextContent(
      "No channel gave a usable score before the cutoff: every communication in the window failed or was skipped",
    );
    expect(screen.getByTestId("review-reason")).toHaveAttribute(
      "data-reason",
      "no_valid_input",
    );
    expect(screen.getByTestId("fused-decision")).toHaveTextContent(
      "It read no input: no channel in its window gave a usable score before the cutoff.",
    );
    expect(screen.getByTestId("fused-decision")).toHaveTextContent(
      "no input counted; 0.50 is the no-signal score",
    );
    expect(screen.getByTestId("fused-inputs-none")).toHaveTextContent(
      "No input to read",
    );
    expect(screen.queryAllByTestId("fused-input")).toHaveLength(0);
    const status = await screen.findByTestId("review-status");
    expect(within(status).getByTestId("review-no-input")).toHaveTextContent(
      "none",
    );
    // Nothing to read: no communication is fetched, and the verdict is still offered.
    expect(api.fetchCommunication).not.toHaveBeenCalled();
    expect(await screen.findByTestId("review-form")).toBeInTheDocument();
    // A verdict keeps no labelled example: there is no scored text to attach it to.
    const noExample =
      "No labelled example is kept: there is no scored text to attach it to; the verdict is recorded on the review.";
    expect(screen.getByTestId("review-case-note")).toHaveTextContent(noExample);
    expect(screen.getByTestId("label-scope")).toHaveTextContent(
      `Your reading of the case. ${noExample}`,
    );
    expect(screen.getByTestId("fused-inputs-none")).not.toHaveTextContent(
      "labels the case",
    );
    expect(screen.queryByTestId("transcript-unavailable")).toBeNull();
  });

  /** A fused decision over `count` emails, k1 to k<count>. */
  function fusedOver(count: number): DecisionOut {
    return {
      ...FUSED,
      inputs: Array.from({ length: count }, (_, i) => ({
        ...FUSED.inputs[1],
        assessment_id: `a${i + 1}`,
        communication_id: `k${i + 1}`,
      })),
    };
  }

  it("reads the first six inputs at once and a later one when asked, and none again after a verdict", async () => {
    const decision = fusedOver(7);
    api.fetchDecision.mockResolvedValue(ok(decision));
    api.fetchCommunication.mockImplementation(async () => ok(EMAIL));
    api.fetchQueue.mockResolvedValue(queue(queueItem({ ...decision })));
    api.create.mockResolvedValue(
      ok({
        id: "r1",
        kind: "decide",
        decision_id: "d1",
        resulting_decision: { ...IN_REVIEW, id: "d9", version: 3 },
        conflict_id: null,
        labeled_example_id: "x1",
        reviewer_display: "reviewer@lab.test",
        reviewer_role: "reviewer",
        verdict: "interested",
        label: "INTERESTED",
        note: "",
        created_at: "2026-11-01T10:00:00Z",
      }),
    );
    const user = userEvent.setup();
    renderDetail();

    const inputs = await screen.findAllByTestId("fused-input");
    expect(inputs).toHaveLength(7);
    await vi.waitFor(() =>
      expect(screen.getAllByTestId("fused-input-text")).toHaveLength(6),
    );
    const read = () =>
      api.fetchCommunication.mock.calls.map(([path]) => path.communication_id);
    expect(read()).not.toContain("k7");
    await user.click(within(inputs[6]).getByTestId("fused-input-show"));
    expect(
      await within(inputs[6]).findByTestId("fused-input-text"),
    ).toBeInTheDocument();
    expect(read().filter((id) => id === "k7")).toHaveLength(1);

    const before = read().length;
    const form = await screen.findByTestId("review-form");
    await user.click(
      within(form).getByRole("radio", { name: "Interested → continue" }),
    );
    await user.click(
      within(form).getByRole("button", { name: "Record verdict" }),
    );
    await screen.findByTestId("review-result");
    // Only the communication the queue linked is read again, not every input.
    await vi.waitFor(() => expect(read()).toHaveLength(before + 1));
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(read().slice(before)).toEqual(["k1"]);
  });

  it("shows each input's loading state, then its own error, and the others' texts", async () => {
    const decision = fusedOver(2);
    let fail: (reason: unknown) => void = () => {};
    api.fetchDecision.mockResolvedValue(ok(decision));
    api.fetchCommunication.mockImplementation(
      (path: { communication_id: string }) =>
        path.communication_id === "k2"
          ? new Promise((_, reject) => {
              fail = reject;
            })
          : Promise.resolve(ok(EMAIL)),
    );
    renderDetail({ communicationId: null });

    const inputs = await screen.findAllByTestId("fused-input");
    expect(
      await within(inputs[1]).findByTestId("fused-input-loading"),
    ).toBeInTheDocument();
    expect(
      await within(inputs[0]).findByTestId("fused-input-text"),
    ).toBeInTheDocument();

    fail({
      success: false,
      error: {
        code: "not_found",
        title: "Not found",
        detail: "Communication not found",
      },
    });
    expect(
      await within(inputs[1]).findByTestId("fused-input-error"),
    ).toHaveTextContent("Communication not found");
    expect(within(inputs[0]).queryByTestId("fused-input-error")).toBeNull();
  });

  it("says a per-communication verdict labels the communication", async () => {
    renderDetail();

    expect(await screen.findByTestId("label-scope")).toHaveTextContent(
      "Your reading of the communication; it is kept as a labelled example.",
    );
    expect(screen.queryByTestId("fused-inputs")).toBeNull();
  });

  it("links the pair's newer window when an older window's version is opened", async () => {
    api.fetchDecision.mockResolvedValue(ok(FUSED));
    api.fetchQueue.mockResolvedValue(
      queue(
        queueItem(
          {
            id: "d5",
            version: 1,
            window_id: "2026-11",
            window_start: "2026-11-01T00:00:00Z",
            window_end: "2026-12-01T00:00:00Z",
          },
          { communication_id: "k5" },
        ),
      ),
    );
    renderDetail();

    const notQueued = await screen.findByTestId("review-not-queued");
    expect(notQueued).toHaveTextContent(
      "The customer's newer window (November 2026) waits for review; this version's window is no longer the pair's current one.",
    );
    expect(
      within(notQueued).getByRole("link", { name: "Open the newer version" }),
    ).toHaveAttribute("href", "/review/decisions/d5?communication=k5");
  });

  it("says a decided decision does not wait for review", async () => {
    api.fetchDecision.mockResolvedValue(
      ok({
        ...IN_REVIEW,
        status: "DECIDED",
        engine_resolution: "Interested",
        to_stop: false,
      }),
    );
    api.fetchQueue.mockResolvedValue(queue());
    renderDetail();

    expect(await screen.findByTestId("review-not-queued")).toHaveTextContent(
      "This decision is decided; it does not wait for review.",
    );
    expect(screen.queryByTestId("review-form")).toBeNull();
  });

  it("shows a member who may not decide the item without the form or the assignment buttons", async () => {
    renderDetail({ canDecide: false });

    expect(
      await screen.findByText("Owners, admins and reviewers record verdicts."),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("review-form")).toBeNull();
    const assignment = screen.getByTestId("review-assignment");
    expect(within(assignment).queryAllByRole("button")).toHaveLength(0);
  });

  it("shows the API's problem when the decision cannot be read", async () => {
    api.fetchDecision.mockRejectedValue({
      success: false,
      error: {
        code: "not_found",
        title: "Not found",
        detail: "Decision not found",
      },
    });
    renderDetail();

    expect(await screen.findByText("Decision not found")).toBeInTheDocument();
    expect(api.fetchQueue).not.toHaveBeenCalled();
  });
});
