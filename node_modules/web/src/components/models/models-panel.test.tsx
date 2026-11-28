import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { candidate, modelVersion } from "@/test/models";

const mocks = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@intentguard/api-client", () => ({
  modelsListOptions: () => ({
    queryKey: ["models"],
    queryFn: () => mocks.list(),
  }),
}));

import { ModelsPanel } from "./models-panel";

function renderPanel() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ModelsPanel />
    </QueryClientProvider>,
  );
}

describe("ModelsPanel", () => {
  beforeEach(() => {
    mocks.list.mockReset();
  });

  it("lists the built-ins and the organization's own, each with its family, version, status and owner", async () => {
    mocks.list.mockResolvedValue({
      success: true,
      data: [
        modelVersion(),
        modelVersion({
          id: "m2",
          name: "zeroshot",
          label: "Zero-shot NLI",
          family: "zeroshot",
          is_default: false,
        }),
        candidate(),
      ],
    });
    renderPanel();

    const rows = await screen.findAllByTestId("model-row");
    expect(rows).toHaveLength(3);
    const [baseline, , demo] = rows;
    expect(
      within(baseline).getByRole("link", { name: "Baseline (TF-IDF)" }),
    ).toHaveAttribute("href", "/models/m1");
    expect(baseline).toHaveTextContent("default");
    expect(within(baseline).getByTestId("model-owner")).toHaveTextContent(
      "Built-in",
    );
    expect(
      within(demo).getByRole("link", {
        name: "Demo TF-IDF (benchmark train split)",
      }),
    ).toHaveAttribute("href", "/models/m9");
    expect(demo).toHaveTextContent("demo-tfidf");
    expect(demo).toHaveTextContent("wts-train-1");
    expect(demo).toHaveTextContent("TF-IDF");
    expect(within(demo).getByTestId("model-owner")).toHaveTextContent(
      "Your organization",
    );
    // Status in a neutral tone: the decision colours belong to decisions.
    const status = within(demo).getByTestId("model-status");
    expect(status).toHaveTextContent("Candidate");
    expect(status.className).not.toMatch(/emerald|red|amber/);
  });

  it("names a project candidate trained from a bundle as the project's, not a built-in", async () => {
    mocks.list.mockResolvedValue({
      success: true,
      data: [
        modelVersion(),
        candidate({
          id: "m7",
          name: "wts-setfit-minilm",
          family: "onnx_classifier",
          owned: false,
        }),
      ],
    });
    renderPanel();

    const [baseline, thesis] = await screen.findAllByTestId("model-row");
    expect(within(baseline).getByTestId("model-owner")).toHaveTextContent(
      "Built-in",
    );
    expect(within(thesis).getByTestId("model-owner")).toHaveTextContent(
      "The project (trained)",
    );
    expect(within(thesis).getByTestId("model-status")).toHaveTextContent(
      "Candidate",
    );
  });

  it("says why the list could not be read", async () => {
    mocks.list.mockRejectedValue({
      success: false,
      error: { code: "forbidden", title: "Forbidden", detail: "Session only" },
    });
    renderPanel();

    expect(await screen.findByText("Session only")).toBeInTheDocument();
  });
});
