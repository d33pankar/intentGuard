import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { batchMention } from "@/lib/batches";
import { batch } from "@/test/batches";

const mocks = vi.hoisted(() => ({ getBatch: vi.fn() }));

vi.mock("@intentguard/api-client", () => ({
  batchesGetOptions: (options: { path: { batch_id: string } }) => ({
    queryKey: ["batch", options.path.batch_id],
    queryFn: () => mocks.getBatch(options.path.batch_id),
  }),
}));

import { BatchOrigin } from "./batch-origin";

function renderOrigin() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <BatchOrigin batchId="b1" />
    </QueryClientProvider>,
  );
}

describe("BatchOrigin", () => {
  beforeEach(() => {
    mocks.getBatch.mockReset();
  });

  it("names the batch a communication came from, and opens it", async () => {
    mocks.getBatch.mockResolvedValue({ success: true, data: batch() });
    renderOrigin();

    const link = await screen.findByRole("link", {
      name: "batch November calls",
    });
    expect(link).toHaveAttribute("href", "/batches/b1");
    expect(screen.getByTestId("batch-origin")).toHaveTextContent(
      "From batch November calls",
    );
    expect(mocks.getBatch).toHaveBeenCalledWith("b1");
  });

  it("names a batch without a name by when it was created", async () => {
    const unnamed = batch({ name: "" });
    mocks.getBatch.mockResolvedValue({ success: true, data: unnamed });
    renderOrigin();

    expect(
      await screen.findByRole("link", { name: batchMention(unnamed) }),
    ).toHaveAttribute("href", "/batches/b1");
    expect(batchMention(unnamed)).toMatch(/^a batch of /);
  });

  it("links the batch while it is read, or when it cannot be", async () => {
    mocks.getBatch.mockRejectedValue({
      success: false,
      error: {
        code: "not_found",
        title: "Not found",
        detail: "Batch not found",
      },
    });
    renderOrigin();

    expect(screen.getByRole("link", { name: "a batch" })).toHaveAttribute(
      "href",
      "/batches/b1",
    );
    await vi.waitFor(() => expect(mocks.getBatch).toHaveBeenCalled());
    expect(screen.getByRole("link", { name: "a batch" })).toBeInTheDocument();
  });
});
