/*
 * Promotion and demotion on the model's page as production wires them:
 * real query keys, so a refusal's invalidation really reads the model again,
 * and the dialog's exit animation, which jsdom lacks, stubbed as a browser
 * runs it (100 ms), so focus is handed over only after it ends.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { refused } from "@/test/datasets";
import { promotionPage } from "@/test/model-api";
import { candidate, evaluationRun } from "@/test/models";

const mocks = vi.hoisted(() => ({
  model: vi.fn(),
  models: vi.fn(),
  campaigns: vi.fn(),
  runs: vi.fn(),
  promotions: vi.fn(),
  history: vi.fn(),
  promote: vi.fn(),
  demote: vi.fn(),
}));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const { withModelApi } = await import("@/test/model-api");
  return withModelApi(await importOriginal(), mocks);
});

import { ModelDetail } from "./model-detail";

const ACTIVE = candidate({ status: "active" });
const REASON = "Measured against the baseline on val";

/** The dialog's exit animation, as a browser runs it: done after 100 ms. */
function exitAnimations() {
  return [
    {
      finished: new Promise<void>((resolve) => setTimeout(resolve, 100)),
      effect: { getTiming: () => ({ duration: 100, iterations: 1 }) },
      pending: false,
      playState: "running",
    },
  ];
}

/** Reads the model as `first`, then as `after` once the page reads it again. */
function readAs(first: unknown, after: unknown) {
  mocks.model
    .mockResolvedValueOnce({ success: true, data: first })
    .mockResolvedValue({ success: true, data: after });
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <ModelDetail modelId="m9" canPromote canReadRuns canViewAudit={false} />
    </QueryClientProvider>,
  );
}

/** The page's heading, where focus goes once an action went through. */
function heading(): HTMLElement {
  return screen.getByTestId("model-title").parentElement as HTMLElement;
}

async function promote(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Promote" }));
  const dialog = await screen.findByTestId("promote-dialog");
  await user.type(within(dialog).getByLabelText("Reason"), REASON);
  await user.click(
    await within(dialog).findByRole("checkbox", { name: /demo-candidate/ }),
  );
  await user.click(
    within(dialog).getByRole("button", { name: "Promote to active" }),
  );
  return dialog;
}

async function demote(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Demote" }));
  const dialog = await screen.findByTestId("demote-dialog");
  await user.type(within(dialog).getByLabelText("Reason"), REASON);
  await user.click(
    within(dialog).getByRole("button", { name: "Demote to candidate" }),
  );
  return dialog;
}

describe("ModelDetail's promotion and demotion", () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) {
      mock.mockReset();
    }
    mocks.models.mockResolvedValue({ success: true, data: [] });
    mocks.campaigns.mockResolvedValue({ success: true, data: [] });
    // The val split holds the run; the test split none.
    mocks.runs.mockImplementation(
      async (options: { query: { split: string } }) => ({
        success: true,
        data: {
          items: options.query.split === "val" ? [evaluationRun()] : [],
          next_cursor: null,
        },
      }),
    );
    mocks.promotions.mockResolvedValue(promotionPage([]));
    Object.defineProperty(Element.prototype, "getAnimations", {
      configurable: true,
      value: exitAnimations,
    });
  });

  afterEach(() => {
    Reflect.deleteProperty(Element.prototype, "getAnimations");
  });

  it("hands focus to the heading after a promotion, once the dialog's exit animation ends", async () => {
    readAs(candidate(), ACTIVE);
    mocks.promote.mockResolvedValue({ success: true, data: ACTIVE });
    const user = userEvent.setup();
    renderPage();

    await promote(user);

    await vi.waitFor(() =>
      expect(screen.queryByTestId("promote-dialog")).toBeNull(),
    );
    await vi.waitFor(() => expect(heading()).toHaveFocus());
    expect(screen.getByTestId("model-status")).toHaveTextContent("Active");
    expect(screen.getByRole("button", { name: "Demote" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Promote" })).toBeNull();
  });

  it("hands focus to the heading after a demotion", async () => {
    readAs(ACTIVE, candidate());
    mocks.demote.mockResolvedValue({ success: true, data: candidate() });
    const user = userEvent.setup();
    renderPage();

    await demote(user);

    await vi.waitFor(() =>
      expect(screen.queryByTestId("demote-dialog")).toBeNull(),
    );
    await vi.waitFor(() => expect(heading()).toHaveFocus());
    expect(screen.getByTestId("model-status")).toHaveTextContent("Candidate");
  });

  it("keeps a promotion's refusal on screen while the page reads the version active, then hands focus to the heading", async () => {
    // Someone promoted it meanwhile: 409, and the page reads it active.
    readAs(candidate(), ACTIVE);
    mocks.promote.mockRejectedValueOnce(
      refused("model_not_candidate", "Only a candidate"),
    );
    const user = userEvent.setup();
    renderPage();

    const dialog = await promote(user);

    await vi.waitFor(() =>
      expect(screen.getByTestId("model-status")).toHaveTextContent("Active"),
    );
    expect(screen.getByTestId("promote-dialog")).toBe(dialog);
    expect(within(dialog).getByTestId("promote-notice")).toHaveTextContent(
      /this version is not one any more/,
    );
    // Closed by hand: its button went with the candidate, so the heading takes focus.
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await vi.waitFor(() =>
      expect(screen.queryByTestId("promote-dialog")).toBeNull(),
    );
    await vi.waitFor(() => expect(heading()).toHaveFocus());
  });

  it("keeps a demotion's refusal on screen while the page reads the version a candidate", async () => {
    readAs(ACTIVE, candidate());
    mocks.demote.mockRejectedValueOnce(
      refused("model_not_active", "Only an active"),
    );
    const user = userEvent.setup();
    renderPage();

    const dialog = await demote(user);

    await vi.waitFor(() =>
      expect(screen.getByTestId("model-status")).toHaveTextContent("Candidate"),
    );
    expect(screen.getByTestId("demote-dialog")).toBe(dialog);
    expect(within(dialog).getByTestId("demote-notice")).toHaveTextContent(
      /this one is not active any more/,
    );
  });

  it("names and links the version of the same name that is active", async () => {
    readAs(candidate(), candidate());
    const other = candidate({
      id: "m8",
      version: "wts-train-0",
      status: "active",
    });
    mocks.models.mockResolvedValue({
      success: true,
      data: [candidate(), other],
    });
    mocks.promote.mockRejectedValueOnce(
      refused("model_name_active", "Another version is active"),
    );
    const user = userEvent.setup();
    renderPage();

    const dialog = await promote(user);

    const notice = await within(dialog).findByText(
      /Another version of this model, demo-tfidf wts-train-0, is active/,
    );
    expect(
      within(notice).getByRole("link", { name: "Open demo-tfidf wts-train-0" }),
    ).toHaveAttribute("href", "/models/m8");
  });
});
