import type { CampaignOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { formatDate } from "@/lib/format";
import { batch, progressOf } from "@/test/batches";

const CAMPAIGNS: CampaignOut[] = [
  {
    id: "c1",
    name: "Default",
    product_id: "p1",
    product_name: "Gold Card",
    is_default: true,
    status: "active",
    window_policy: "default",
    created_at: "2026-10-30T10:00:00Z",
    model_version: null,
  },
];

const mocks = vi.hoisted(() => ({ listCampaigns: vi.fn() }));

vi.mock("@intentguard/api-client", () => ({
  campaignsListOptions: () => ({
    queryKey: ["campaigns"],
    queryFn: () => mocks.listCampaigns(),
  }),
}));

import { BatchProgressCard, BatchSummaryCard } from "./batch-cards";

function wrap(children: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** The summary's terms and what each says, in order. */
function summaryEntries(): [string, string][] {
  const card = screen.getByTestId("batch-summary");
  const terms = within(card).getAllByRole("term");
  const definitions = within(card).getAllByRole("definition");
  return terms.map((term, i) => [
    term.textContent ?? "",
    definitions[i].textContent ?? "",
  ]);
}

describe("BatchSummaryCard", () => {
  beforeEach(() => {
    mocks.listCampaigns.mockReset();
    mocks.listCampaigns.mockResolvedValue({ success: true, data: CAMPAIGNS });
  });

  it("says where the batch came from, who created it, when each step happened, and its defaults", async () => {
    const done = batch({
      status: "completed",
      completed_at: "2026-11-21T10:32:00Z",
      defaults: { campaign_id: "c1", model: "zeroshot", prompt_style: "role" },
    });
    render(wrap(<BatchSummaryCard batch={done} />));

    await screen.findByText("Gold Card · Default");
    expect(summaryEntries()).toEqual([
      ["Source", "Upload"],
      ["Format", "JSONL"],
      ["File", "november-calls.jsonl"],
      ["Records", "4"],
      ["Created by", "owner@lab.test"],
      ["Created", formatDate(done.created_at)],
      ["Finalized", formatDate(done.finalized_at)],
      ["Completed", formatDate(done.completed_at)],
      [
        "Defaults",
        "Campaign: Gold Card · DefaultModel: zeroshotPrompt style: role",
      ],
    ]);
  });

  it("shows a batch sent through the API, its channel in words and its product by code", () => {
    const sent = batch({
      source: "api",
      format: "json",
      source_name: "",
      status: "cancelled",
      finalized_at: null,
      cancelled_at: "2026-11-21T10:31:00Z",
      defaults: { product_code: "gold-card", channel: "chat" },
    });
    render(wrap(<BatchSummaryCard batch={sent} />));

    expect(summaryEntries()).toEqual([
      ["Source", "API"],
      ["Format", "JSON"],
      ["File", "—"],
      ["Records", "4"],
      ["Created by", "owner@lab.test"],
      ["Created", formatDate(sent.created_at)],
      ["Cancelled", formatDate(sent.cancelled_at)],
      ["Defaults", "Product code: gold-cardChannel: Chat"],
    ]);
    // Without a campaign among the defaults, no campaign is looked up.
    expect(mocks.listCampaigns).not.toHaveBeenCalled();
  });

  it("shows a batch the inbox brought as the inbox's: its loose transcripts, its creator", () => {
    const found = batch({
      source: "discovery",
      format: "txt",
      source_name: "",
      actor_display: "discovery",
      finalized_at: null,
      defaults: {},
    });
    render(wrap(<BatchSummaryCard batch={found} />));

    const entries = Object.fromEntries(summaryEntries());
    expect(entries.Source).toBe("Inbox");
    expect(entries.Format).toBe("Text files");
    expect(entries["Created by"]).toBe("Inbox");
  });

  it("says when the batch has no defaults", () => {
    render(wrap(<BatchSummaryCard batch={batch({ defaults: {} })} />));

    expect(screen.getByTestId("batch-defaults")).toHaveTextContent(
      "None: each record names its own",
    );
  });

  it("shows a campaign it cannot name by its id", async () => {
    mocks.listCampaigns.mockResolvedValue({ success: true, data: [] });
    render(
      wrap(
        <BatchSummaryCard batch={batch({ defaults: { campaign_id: "c9" } })} />,
      ),
    );

    await vi.waitFor(() => expect(mocks.listCampaigns).toHaveBeenCalled());
    expect(screen.getByTestId("batch-defaults")).toHaveTextContent(
      "Campaign: c9",
    );
  });
});

describe("BatchProgressCard", () => {
  it("counts the records by outcome and the communications by scoring status, with a bar", () => {
    const working = batch({
      progress: progressOf(
        { pending: 1, created: 2, duplicate: 1, rejected: 1 },
        { scored: 1, pending: 1 },
      ),
    });
    render(<BatchProgressCard batch={working} follow="stream" />);

    expect(
      screen.getByRole("progressbar", { name: "Records settled" }),
    ).toHaveAttribute("value", "80");
    expect(screen.getByTestId("batch-settled")).toHaveTextContent(
      "4 of 5 records settled",
    );
    expect(
      [
        "pending",
        "created",
        "duplicate",
        "rejected",
        "identity_conflict",
        "failed",
        "cancelled",
      ].map((o) => screen.getByTestId(`batch-count-${o}`).textContent),
    ).toEqual(["1", "2", "1", "1", "0", "0", "0"]);
    expect(
      ["pending", "scored", "failed", "skipped"].map(
        (s) => screen.getByTestId(`batch-scoring-${s}`).textContent,
      ),
    ).toEqual(["1", "1", "0", "0"]);
    // A count of nothing recedes.
    expect(screen.getByTestId("batch-count-failed")).toHaveClass(
      "text-muted-foreground",
    );
    expect(screen.getByTestId("batch-count-created")).not.toHaveClass(
      "text-muted-foreground",
    );
  });

  it.each([
    ["stream", "Live: the counts change as the batch works."],
    [
      "poll",
      "The live updates are unavailable; the counts are read every few seconds.",
    ],
    ["none", "The batch has ended; these are its final counts."],
  ] as const)("says how it keeps up when following by %s", (follow, text) => {
    render(<BatchProgressCard batch={batch()} follow={follow} />);

    expect(screen.getByTestId("batch-follow")).toHaveTextContent(text);
  });

  it("says what a batch whose records are all settled still waits for", () => {
    const scoring = batch({
      progress: progressOf(
        { created: 2, rejected: 1 },
        { pending: 1, scored: 1 },
      ),
    });
    const { rerender } = render(
      <BatchProgressCard batch={scoring} follow="stream" />,
    );

    expect(screen.getByTestId("batch-scoring-wait")).toHaveTextContent(
      "Every record is settled; the batch completes once its communications are scored.",
    );

    // A cancelled batch's communications are scored all the same.
    rerender(
      <BatchProgressCard
        batch={{ ...scoring, status: "cancelled" }}
        follow="stream"
      />,
    );
    expect(screen.getByTestId("batch-scoring-wait")).toHaveTextContent(
      "The batch is cancelled; the communications it had created are still being scored.",
    );

    // Nothing left to score: nothing to wait for.
    rerender(
      <BatchProgressCard
        batch={{
          ...scoring,
          status: "cancelled",
          progress: progressOf({ created: 2, rejected: 1 }, { scored: 2 }),
        }}
        follow="none"
      />,
    );
    expect(screen.queryByTestId("batch-scoring-wait")).toBeNull();
  });

  it("waits for nothing while records are still pending", () => {
    render(
      <BatchProgressCard
        batch={batch({
          progress: progressOf({ pending: 2, created: 1 }, { pending: 1 }),
        })}
        follow="stream"
      />,
    );

    expect(screen.queryByTestId("batch-scoring-wait")).toBeNull();
  });
});
