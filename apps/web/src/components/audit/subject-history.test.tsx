import type { AuditEventOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchHistory = vi.fn();
// The real key helper stays: the history is cached under the audit trail's key.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    auditEventsListOptions: (
      options: Parameters<typeof actual.auditEventsListQueryKey>[0],
    ) => ({
      queryKey: actual.auditEventsListQueryKey(options),
      queryFn: () => fetchHistory(options?.query),
    }),
  };
});

import { RECENT_EVENTS, SubjectHistory } from "./subject-history";

function event(
  id: string,
  action: string,
  changes: AuditEventOut["changes"],
): AuditEventOut {
  return {
    id,
    created_at: "2026-11-01T10:00:00Z",
    action,
    subject_type: "customer",
    subject_id: "u1",
    subject_label: "MID-000007",
    actor_kind: "member",
    actor_user_id: "user-1",
    actor_api_key_id: null,
    actor_display: "owner@lab.test",
    actor_role: "owner",
    changes,
    context: {},
    request_id: "",
  };
}

function renderHistory() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <SubjectHistory subjectType="customer" subjectId="u1" />
    </QueryClientProvider>,
  );
}

describe("SubjectHistory", () => {
  beforeEach(() => {
    fetchHistory.mockReset();
  });

  it("lists the subject's latest events with what changed, who and when", async () => {
    fetchHistory.mockResolvedValue({
      success: true,
      data: {
        items: [
          event("e3", "customer.updated", {
            address: { changed: true },
            full_name: { changed: true },
          }),
          event("e2", "identifier.added", {}),
          event("e1", "customer.created", {}),
        ],
        next_cursor: "more",
      },
    });
    renderHistory();

    const list = await screen.findByTestId("subject-history");
    expect(fetchHistory).toHaveBeenCalledWith({
      subject_type: "customer",
      subject_id: "u1",
      limit: RECENT_EVENTS,
    });
    const [updated, added, created] = Array.from(list.children);
    expect(updated).toHaveTextContent("customer.updated");
    expect(updated).toHaveTextContent("owner@lab.test");
    // A customer's name and address are personal data: only that they changed.
    expect(
      within(updated as HTMLElement)
        .getAllByRole("listitem")
        .map((change) => change.textContent),
    ).toEqual(["address changed", "full_name changed"]);
    expect(updated).not.toHaveTextContent("→");
    expect(added).toHaveTextContent("identifier.added");
    expect(created).toHaveTextContent("customer.created");
    expect(within(created as HTMLElement).getByText("—")).toBeInTheDocument();
  });

  it("says so when nothing is recorded for the subject", async () => {
    fetchHistory.mockResolvedValue({
      success: true,
      data: { items: [], next_cursor: null },
    });
    renderHistory();

    expect(
      await screen.findByText("No changes recorded yet."),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("subject-history")).toBeNull();
  });

  it("shows the API's problem when the history cannot be read", async () => {
    fetchHistory.mockRejectedValue({
      success: false,
      error: {
        code: "rate_limited",
        title: "Too many requests",
        detail: "Too many requests; try again in a minute.",
      },
    });
    renderHistory();

    expect(
      await screen.findByText("Too many requests; try again in a minute."),
    ).toBeInTheDocument();
  });
});
