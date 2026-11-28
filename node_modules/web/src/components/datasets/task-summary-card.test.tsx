import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { task } from "@/test/datasets";

const api = vi.hoisted(() => ({ listCampaigns: vi.fn() }));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    campaignsListOptions: (
      options: Parameters<typeof actual.campaignsListQueryKey>[0],
    ) => ({
      queryKey: actual.campaignsListQueryKey(options),
      queryFn: () => api.listCampaigns(),
    }),
  };
});

import { TaskSummaryCard } from "./task-summary-card";

function renderCard(selection: Record<string, unknown>, instructions = "") {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <TaskSummaryCard task={task({ selection, instructions })} />
    </QueryClientProvider>,
  );
}

describe("TaskSummaryCard", () => {
  beforeEach(() => {
    api.listCampaigns.mockReset();
    api.listCampaigns.mockResolvedValue({
      success: true,
      data: [
        {
          id: "c1",
          name: "Default",
          product_id: "p1",
          product_name: "Gold Card",
        },
      ],
    });
  });

  it("names the campaign, the days and the channel that chose the items", async () => {
    renderCard(
      {
        campaign_id: "c1",
        event_from: "2026-11-01T00:00:00+00:00",
        event_to: "2026-11-22T00:00:00+00:00",
        channel: "call",
        not_in_other_task: true,
        sample_size: 2,
        seed: 3,
        matched: 2,
        chosen: 2,
      },
      "Read the customer's turns.",
    );

    expect(await screen.findByText("Gold Card · Default")).toBeInTheDocument();
    expect(
      screen.getByText("2026-11-01 to 2026-11-21 (UTC)"),
    ).toBeInTheDocument();
    expect(screen.getByText("Call")).toBeInTheDocument();
    expect(screen.getByTestId("task-sample")).toHaveTextContent(
      "2 drawn of 2 matching; asked for 2, seed 3",
    );
    expect(screen.getByTestId("task-instructions")).toHaveTextContent(
      "Read the customer's turns.",
    );
  });

  it("reads no campaign for a task that took any, and says it has no instructions", () => {
    renderCard({ campaign_id: null, not_in_other_task: false, sample_size: 5 });

    expect(screen.getByText("Any campaign")).toBeInTheDocument();
    expect(screen.getByText("Any time")).toBeInTheDocument();
    expect(screen.getByText("None given.")).toBeInTheDocument();
    expect(api.listCampaigns).not.toHaveBeenCalled();
  });
});
