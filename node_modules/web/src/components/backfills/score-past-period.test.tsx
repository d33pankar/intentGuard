import {
  backfillsListQueryKey,
  llmCredentialsListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { backfill, estimate } from "@/test/backfills";
import { refusal } from "@/test/llm";
import { campaignUsing, candidate } from "@/test/models";

const mocks = vi.hoisted(() => ({
  campaigns: vi.fn(),
  estimate: vi.fn(),
  create: vi.fn(),
  cancel: vi.fn(),
  list: vi.fn(),
  get: vi.fn(),
}));

// Real query keys, answers from the mocks.
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  type Options<T extends (...args: never[]) => unknown> = Parameters<T>[0];
  return {
    ...actual,
    campaignsListOptions: (
      o?: Options<typeof actual.campaignsListOptions>,
    ) => ({
      ...actual.campaignsListOptions(o),
      queryFn: () => mocks.campaigns(o),
    }),
    backfillsListInfiniteOptions: (
      o: Options<typeof actual.backfillsListInfiniteOptions>,
    ) => ({
      ...actual.backfillsListInfiniteOptions(o),
      queryFn: () => mocks.list(o),
    }),
    backfillsGetOptions: (o: Options<typeof actual.backfillsGetOptions>) => ({
      ...actual.backfillsGetOptions(o),
      queryFn: () => mocks.get(o),
    }),
    backfillsEstimateMutation: () => ({
      mutationFn: (o: unknown) => mocks.estimate(o),
    }),
    backfillsCreateMutation: () => ({
      mutationFn: (o: unknown) => mocks.create(o),
    }),
    backfillsCancelMutation: () => ({
      mutationFn: (o: unknown) => mocks.cancel(o),
    }),
  };
});

import { ScorePastPeriod } from "./score-past-period";

/** The day the tests run on: the form opens on the 30 days up to it. */
const NOW = new Date("2026-11-22T10:00:00Z");
const FROM = "2026-10-24T00:00:00.000Z";
const TO = "2026-11-23T00:00:00.000Z";

const LOCAL = candidate();
const ANTHROPIC = candidate({
  id: "m10",
  name: "demo-llm",
  version: "v1",
  family: "llm",
  llm: {
    credential_id: "k1",
    host: "api.anthropic.com:443",
    model: "claude-model",
    prompt_version: "wts-llm-1",
    provider: "anthropic",
  },
});

const PAGE = { success: true, data: { items: [], next_cursor: null } };

function renderCard(model = LOCAL, initialCampaignId = "") {
  // The app's own query defaults (`app-providers.tsx`).
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: 30_000 },
      mutations: { retry: 0 },
    },
  });
  client.setQueryData(llmCredentialsListQueryKey(), {
    success: true,
    data: [],
  });
  const view = render(
    <QueryClientProvider client={client}>
      <ScorePastPeriod model={model} initialCampaignId={initialCampaignId} />
    </QueryClientProvider>,
  );
  return { client, ...view };
}

/** The request an estimate for the default period and campaign sends. */
function requestOf(fields: Record<string, unknown> = {}) {
  return {
    campaign_id: "c1",
    range_from: FROM,
    range_to: TO,
    limit: 100,
    mode: "jobs",
    prompt_style: "",
    ...fields,
  };
}

async function chooseCampaign(user: ReturnType<typeof userEvent.setup>) {
  const select = await screen.findByLabelText("Campaign");
  await waitFor(() =>
    expect(within(select).getAllByRole("option")).toHaveLength(2),
  );
  await user.selectOptions(select, "c1");
}

async function estimateIt(
  user: ReturnType<typeof userEvent.setup>,
  result = estimate(),
) {
  mocks.estimate.mockResolvedValue({ success: true, data: result });
  await chooseCampaign(user);
  await user.click(screen.getByRole("button", { name: "Estimate" }));
  return screen.findByTestId("backfill-estimate");
}

describe("ScorePastPeriod", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
    for (const mock of Object.values(mocks)) {
      mock.mockReset();
    }
    mocks.campaigns.mockResolvedValue({
      success: true,
      data: [campaignUsing()],
    });
    mocks.list.mockResolvedValue(PAGE);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("opens on the last 30 UTC days and a small limit, and estimates nothing until a campaign is chosen", async () => {
    const user = userEvent.setup();
    renderCard();

    expect(await screen.findByLabelText("From")).toHaveValue("2026-10-24");
    expect(screen.getByLabelText("To")).toHaveValue("2026-11-22");
    expect(screen.getByLabelText("Limit")).toHaveValue(100);
    expect(screen.getByText(/At most 10,000 calls/)).toBeInTheDocument();
    // Only shadow rows are written, said before anything is asked.
    expect(screen.getByTestId("score-past-period")).toHaveTextContent(
      "Only shadow rows are written: nothing this model says decides anything.",
    );

    await user.click(screen.getByRole("button", { name: "Estimate" }));

    await waitFor(() =>
      expect(screen.getByLabelText("Campaign")).toHaveAttribute(
        "aria-invalid",
        "true",
      ),
    );
    expect(mocks.estimate).not.toHaveBeenCalled();
  });

  it("asks for the estimate over whole UTC days, and shows the count, requests, characters, bytes, cap and consent", async () => {
    const user = userEvent.setup();
    renderCard(ANTHROPIC);

    const shown = await estimateIt(
      user,
      estimate({
        count: 40,
        requests: 40,
        characters: 91_000,
        characters_sampled: true,
        request_bytes: 250_000,
        cap_remaining: 160,
      }),
    );

    expect(mocks.estimate).toHaveBeenCalledWith({
      path: { model_id: "m10" },
      body: requestOf(),
    });
    expect(
      within(shown).getByTestId("backfill-estimate-count"),
    ).toHaveTextContent("40 calls");
    expect(
      within(shown).getByTestId("backfill-estimate-requests"),
    ).toHaveTextContent(
      "Up to 40 requests; a call a guard decides (an opt-out, a bare reply) sends none",
    );
    // Measured on a sample: it says so.
    expect(
      within(shown).getByTestId("backfill-estimate-characters"),
    ).toHaveTextContent(
      "About 91,000 characters, measured on a sample of the calls and scaled to all of them",
    );
    // A provider batch's size is a batch's figure: a jobs estimate leaves it out.
    expect(within(shown).queryByTestId("backfill-estimate-bytes")).toBeNull();
    expect(
      within(shown).getByTestId("backfill-estimate-cap"),
    ).toHaveTextContent("160 requests left today (UTC).");
    expect(
      within(shown).getByTestId("backfill-estimate-consent"),
    ).toHaveTextContent("Granted for the credential's host.");
    expect(
      screen.getByRole("button", { name: "Review and start" }),
    ).toBeEnabled();
  });

  it("says a measured character count as it is, and a local model's as sending nothing", async () => {
    const user = userEvent.setup();
    renderCard(LOCAL);

    const shown = await estimateIt(
      user,
      estimate({
        requests: 0,
        characters: 0,
        request_bytes: 0,
        cap_remaining: null,
        consent_granted: null,
      }),
    );

    expect(
      within(shown).getByTestId("backfill-estimate-requests"),
    ).toHaveTextContent("None: this model scores here");
    expect(within(shown).queryByTestId("backfill-estimate-cap")).toBeNull();
    expect(within(shown).queryByTestId("backfill-estimate-consent")).toBeNull();
    expect(
      screen.getByRole("button", { name: "Review and start" }),
    ).toBeEnabled();
  });

  it("repeats the count in a confirmation and says what starting does, then starts with the estimate's token", async () => {
    mocks.create.mockResolvedValue({
      success: true,
      data: backfill({ total: 3 }),
    });
    const user = userEvent.setup();
    const { client } = renderCard(ANTHROPIC);
    await estimateIt(user);

    await user.click(screen.getByRole("button", { name: "Review and start" }));

    const dialog = await screen.findByTestId("start-backfill-dialog");
    expect(
      within(dialog).getByRole("heading", {
        name: "Score 3 past calls with demo-llm v1?",
      }),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByTestId("start-backfill-count"),
    ).toHaveTextContent(
      "3 calls of Gold Card · Default, 2026-10-24 to 2026-11-22 (UTC), will be scored with one job per call.",
    );
    expect(within(dialog).getByTestId("start-shadow-only")).toHaveTextContent(
      "Only shadow rows are written. Nothing this scoring says decides anything",
    );
    expect(within(dialog).getByTestId("start-cap")).toHaveTextContent(
      "Every request counts against the credential's daily cap: up to 3 requests of the 197 left today (UTC), each on the day it is sent.",
    );
    expect(within(dialog).getByTestId("start-destination")).toHaveTextContent(
      "sent to api.anthropic.com:443 (Anthropic)",
    );
    // A jobs backfill says nothing of a provider holding a batch.
    expect(within(dialog).queryByTestId("start-batch")).toBeNull();
    expect(mocks.create).not.toHaveBeenCalled();

    await user.click(
      within(dialog).getByRole("button", { name: "Score 3 calls" }),
    );

    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith({
        path: { model_id: "m10" },
        body: { ...requestOf(), count_token: "token-3" },
      }),
    );
    expect(await screen.findByTestId("backfill-started")).toHaveTextContent(
      "Started: 3 calls are being scored. Its progress is in the list below.",
    );
    // The estimate was for that start alone: it is gone, and the list is read again.
    expect(screen.queryByTestId("backfill-estimate")).toBeNull();
    expect(
      client.getQueryState(backfillsListQueryKey({ path: { model_id: "m10" } }))
        ?.isInvalidated ?? true,
    ).toBe(true);
    expect(
      client.getQueryState(llmCredentialsListQueryKey())?.isInvalidated,
    ).toBe(true);
  });

  it("says, for a local model, that nothing leaves and no cap applies", async () => {
    const user = userEvent.setup();
    renderCard(LOCAL);
    await estimateIt(
      user,
      estimate({ requests: 0, cap_remaining: null, consent_granted: null }),
    );

    await user.click(screen.getByRole("button", { name: "Review and start" }));

    const dialog = await screen.findByTestId("start-backfill-dialog");
    expect(within(dialog).getByTestId("start-local")).toHaveTextContent(
      "no request leaves IntentGuard and no daily cap applies",
    );
    expect(within(dialog).queryByTestId("start-cap")).toBeNull();
  });

  it("asks for a new estimate when the calls in range changed (422 backfill_changed), and starts nothing", async () => {
    mocks.create.mockRejectedValue(refusal("backfill_changed"));
    const user = userEvent.setup();
    renderCard(ANTHROPIC);
    await estimateIt(user);
    await user.click(screen.getByRole("button", { name: "Review and start" }));
    const dialog = await screen.findByTestId("start-backfill-dialog");

    await user.click(
      within(dialog).getByRole("button", { name: "Score 3 calls" }),
    );

    expect(await screen.findByTestId("backfill-notice")).toHaveTextContent(
      "The calls in this range changed since the estimate you saw: estimate again to see the new count before starting.",
    );
    await waitFor(() =>
      expect(screen.queryByTestId("start-backfill-dialog")).toBeNull(),
    );
    // The old estimate cannot be started again; a new one can be asked for.
    expect(screen.queryByTestId("backfill-estimate")).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Review and start" }),
    ).toBeNull();
    expect(screen.getByRole("button", { name: "Estimate" })).toBeEnabled();
    expect(mocks.create).toHaveBeenCalledTimes(1);
  });

  it("keeps a refusal that leaves the estimate good in the dialog (409 backfill_in_progress)", async () => {
    mocks.create.mockRejectedValue(refusal("backfill_in_progress"));
    const user = userEvent.setup();
    renderCard(ANTHROPIC);
    await estimateIt(user);
    await user.click(screen.getByRole("button", { name: "Review and start" }));
    const dialog = await screen.findByTestId("start-backfill-dialog");

    await user.click(
      within(dialog).getByRole("button", { name: "Score 3 calls" }),
    );

    expect(
      await within(dialog).findByTestId("start-backfill-notice"),
    ).toHaveTextContent("already being scored over this campaign");
    expect(screen.getByTestId("start-backfill-dialog")).toBeInTheDocument();
  });

  it("says why starting is refused when the cap or the consent moved (409), and asks again", async () => {
    mocks.create.mockRejectedValue(refusal("llm_daily_cap_reached"));
    const user = userEvent.setup();
    renderCard(ANTHROPIC);
    await estimateIt(user);
    await user.click(screen.getByRole("button", { name: "Review and start" }));
    const dialog = await screen.findByTestId("start-backfill-dialog");

    await user.click(
      within(dialog).getByRole("button", { name: "Score 3 calls" }),
    );

    expect(await screen.findByTestId("backfill-notice")).toHaveTextContent(
      "fewer requests left today than this range needs",
    );
    expect(screen.queryByTestId("backfill-estimate")).toBeNull();
  });

  it("holds an estimate to the form it was made for: a change leaves it dimmed, with nothing to start", async () => {
    const user = userEvent.setup();
    renderCard(ANTHROPIC);
    await estimateIt(user);
    expect(screen.getByTestId("backfill-estimated")).toHaveAttribute(
      "data-fresh",
      "true",
    );

    const limit = screen.getByLabelText("Limit");
    await user.clear(limit);
    await user.type(limit, "50");

    expect(screen.getByTestId("backfill-estimated")).toHaveAttribute(
      "data-fresh",
      "false",
    );
    expect(screen.getByTestId("backfill-stale")).toHaveTextContent(
      "The form changed since this estimate: estimate again to start.",
    );
    expect(
      screen.queryByRole("button", { name: "Review and start" }),
    ).toBeNull();

    // Back to what was estimated: it holds again.
    await user.clear(limit);
    await user.type(limit, "100");
    expect(screen.getByTestId("backfill-estimated")).toHaveAttribute(
      "data-fresh",
      "true",
    );
  });

  it.each([
    [
      "no call left to score",
      estimate({ count: 0, requests: 0, characters: 0 }),
      /Nothing to score in this range/,
    ],
    [
      "no consent",
      estimate({ consent_granted: false }),
      /No owner's consent stands/,
    ],
    [
      "too little of the cap left",
      estimate({ cap_remaining: 2 }),
      /fewer requests left today than this range needs/,
    ],
  ])("cannot start with %s, and says why", async (_name, result, text) => {
    const user = userEvent.setup();
    renderCard(ANTHROPIC);

    const shown = await estimateIt(user, result);

    expect(
      within(shown).getByTestId("backfill-estimate-blocker"),
    ).toHaveTextContent(text);
    expect(
      screen.getByRole("button", { name: "Review and start" }),
    ).toBeDisabled();
  });

  it("offers the provider's batch interface only once an estimate says the model has one and the range fits", async () => {
    const user = userEvent.setup();
    renderCard(ANTHROPIC);
    const mode = await screen.findByLabelText("How it is scored");
    expect(within(mode).getAllByRole("option")).toHaveLength(1);

    await estimateIt(user, estimate({ batch_supported: true }));

    expect(
      within(screen.getByLabelText("How it is scored"))
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["One job per call", "The provider's batch interface"]);
  });

  it("starts a provider batch after its own estimate, and says the provider holds the texts", async () => {
    mocks.create.mockResolvedValue({
      success: true,
      data: backfill({ mode: "provider_batch" }),
    });
    const user = userEvent.setup();
    renderCard(ANTHROPIC);
    await estimateIt(user, estimate({ batch_supported: true }));

    await user.selectOptions(
      screen.getByLabelText("How it is scored"),
      "provider_batch",
    );
    // The estimate was for jobs: nothing to start until it is made for the batch.
    expect(
      screen.queryByRole("button", { name: "Review and start" }),
    ).toBeNull();
    mocks.estimate.mockResolvedValue({
      success: true,
      data: estimate({
        batch_supported: true,
        fits_one_batch: true,
        count_token: "token-batch",
      }),
    });
    await user.click(screen.getByRole("button", { name: "Estimate" }));
    await user.click(
      await screen.findByRole("button", { name: "Review and start" }),
    );

    expect(mocks.estimate).toHaveBeenLastCalledWith({
      path: { model_id: "m10" },
      body: requestOf({ mode: "provider_batch" }),
    });
    const dialog = await screen.findByTestId("start-backfill-dialog");
    expect(within(dialog).getByTestId("start-batch")).toHaveTextContent(
      "the provider holds the texts until its batch ends, and keeps the batch's results for its own retention period",
    );
    expect(within(dialog).getByTestId("start-cap")).toHaveTextContent(
      "all of them on the day the batch is submitted",
    );
    // The batch's size is shown for the estimate made for a batch.
    expect(screen.getByTestId("backfill-estimate-bytes")).toHaveTextContent(
      "about 4.9 KiB",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Score 3 calls" }),
    );
    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith({
        path: { model_id: "m10" },
        body: {
          ...requestOf({ mode: "provider_batch" }),
          count_token: "token-batch",
        },
      }),
    );
  });

  it("goes back to jobs when the range does not fit one provider batch, and asks to estimate again", async () => {
    const user = userEvent.setup();
    renderCard(ANTHROPIC);
    await estimateIt(user, estimate({ batch_supported: true }));
    await user.selectOptions(
      screen.getByLabelText("How it is scored"),
      "provider_batch",
    );
    mocks.estimate.mockResolvedValue({
      success: true,
      data: estimate({ batch_supported: true, fits_one_batch: false }),
    });

    await user.click(screen.getByRole("button", { name: "Estimate" }));

    expect(await screen.findByTestId("backfill-notice")).toHaveTextContent(
      "The provider's batch interface is not offered for this range: it is back to one job per call. Estimate again.",
    );
    expect(screen.getByLabelText("How it is scored")).toHaveValue("jobs");
    expect(screen.queryByTestId("backfill-estimate")).toBeNull();
  });

  it("shows an estimate refused for the mode (422 backfill_mode_unsupported) at the mode, which goes back to jobs", async () => {
    const user = userEvent.setup();
    renderCard(ANTHROPIC);
    await estimateIt(user, estimate({ batch_supported: true }));
    await user.selectOptions(
      screen.getByLabelText("How it is scored"),
      "provider_batch",
    );
    // The API names the `mode` field, as it does for a model without a batch interface.
    mocks.estimate.mockRejectedValue(
      refusal("backfill_mode_unsupported", [
        { field: "mode", message: "use `jobs` for this model version" },
      ]),
    );

    await user.click(screen.getByRole("button", { name: "Estimate" }));

    expect(await screen.findByTestId("backfill-mode-error")).toHaveTextContent(
      "only an Anthropic or a Google model can",
    );
    expect(screen.getByLabelText("How it is scored")).toHaveValue("jobs");
    expect(screen.getByTestId("backfill-notice")).toBeEmptyDOMElement();
    expect(screen.queryByTestId("backfill-estimate")).toBeNull();
  });

  it("puts the API's refusal of the limit at its field", async () => {
    mocks.estimate.mockRejectedValue(
      refusal("invalid_input", [{ field: "limit", message: "1 to 10000" }]),
    );
    const user = userEvent.setup();
    renderCard(LOCAL);
    await chooseCampaign(user);

    await user.click(screen.getByRole("button", { name: "Estimate" }));

    expect(
      await screen.findByText("The limit is 1 to 10,000 calls."),
    ).toBeInTheDocument();
  });

  it("refuses a limit past 10,000 and a period that ends before it starts, before anything is sent", async () => {
    const user = userEvent.setup();
    renderCard(LOCAL);
    await chooseCampaign(user);
    const limit = screen.getByLabelText("Limit");
    await user.clear(limit);
    await user.type(limit, "10001");
    await user.clear(screen.getByLabelText("To"));
    await user.type(screen.getByLabelText("To"), "2026-10-01");

    await user.click(screen.getByRole("button", { name: "Estimate" }));

    expect(await screen.findByText("1 to 10,000 calls")).toBeInTheDocument();
    expect(
      screen.getByText("The period ends before it starts"),
    ).toBeInTheDocument();
    expect(mocks.estimate).not.toHaveBeenCalled();
  });

  it("keeps the campaign a link names chosen when the campaigns are read after the form opens", async () => {
    const user = userEvent.setup();
    mocks.estimate.mockResolvedValue({ success: true, data: estimate() });
    let answer: (value: unknown) => void = () => {};
    mocks.campaigns.mockImplementation(
      () =>
        new Promise((resolve) => {
          answer = resolve;
        }),
    );
    renderCard(LOCAL, "c1");
    // Before the list is read: the linked campaign, chosen.
    const select = await screen.findByLabelText("Campaign");
    expect(select).toHaveValue("c1");
    expect(select).toBeDisabled();

    answer({ success: true, data: [campaignUsing()] });

    // The list's own option replaces it, and the select still shows it.
    await waitFor(() => expect(select).toBeEnabled());
    expect(
      within(select)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Choose a campaign", "Gold Card · Default"]);
    expect(select).toHaveValue("c1");

    await user.click(screen.getByRole("button", { name: "Estimate" }));

    await waitFor(() =>
      expect(mocks.estimate).toHaveBeenCalledWith({
        path: { model_id: "m9" },
        body: requestOf(),
      }),
    );
  });

  it("offers a prompt style only to a model that has styles", async () => {
    const user = userEvent.setup();
    const styled = candidate({
      prompt_styles: ["direct", "literal"],
      default_prompt_style: "literal",
    });
    renderCard(styled);
    await estimateIt(user);

    expect(screen.getByLabelText("Prompt style")).toHaveValue("literal");
    expect(mocks.estimate).toHaveBeenCalledWith({
      path: { model_id: "m9" },
      body: requestOf({ prompt_style: "literal" }),
    });
  });

  it("says when the campaigns could not be read", async () => {
    mocks.campaigns.mockRejectedValue(refusal("rate_limited"));
    renderCard(LOCAL);

    expect(
      await screen.findByTestId("backfill-campaigns-error"),
    ).toHaveTextContent(
      "The campaigns could not be read (rate_limited title).",
    );
  });

  it("cannot start the old estimate while a new one is being asked for", async () => {
    const user = userEvent.setup();
    renderCard(ANTHROPIC);
    await estimateIt(user);
    expect(
      screen.getByRole("button", { name: "Review and start" }),
    ).toBeEnabled();
    let answer: (value: unknown) => void = () => {};
    mocks.estimate.mockImplementation(
      () =>
        new Promise((resolve) => {
          answer = resolve;
        }),
    );

    await user.click(screen.getByRole("button", { name: "Estimate" }));

    expect(
      await screen.findByRole("button", { name: "Estimating…" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Review and start" }),
    ).toBeDisabled();

    answer({ success: true, data: estimate({ count: 5, requests: 5 }) });

    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Review and start" }),
      ).toBeEnabled(),
    );
    expect(screen.getByTestId("backfill-estimate-count")).toHaveTextContent(
      "5 calls",
    );
  });

  it("announces the estimate in a live region that is there before it arrives", async () => {
    const user = userEvent.setup();
    renderCard(ANTHROPIC);
    const region = await screen.findByTestId("backfill-estimate-region");
    expect(region).toHaveAttribute("aria-live", "polite");
    expect(region).toBeEmptyDOMElement();

    await estimateIt(user);

    expect(
      within(screen.getByTestId("backfill-estimate-region")).getByTestId(
        "backfill-estimate-count",
      ),
    ).toHaveTextContent("3 calls");
  });

  it("hands focus to the answer once the confirmation is gone: the started line, or the notice", async () => {
    mocks.create.mockResolvedValueOnce({
      success: true,
      data: backfill({ total: 3 }),
    });
    const user = userEvent.setup();
    renderCard(ANTHROPIC);
    await estimateIt(user);
    await user.click(screen.getByRole("button", { name: "Review and start" }));
    let dialog = await screen.findByTestId("start-backfill-dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Score 3 calls" }),
    );

    await waitFor(() =>
      expect(screen.getByTestId("backfill-started")).toHaveFocus(),
    );

    // The same for an estimate that no longer holds.
    mocks.create.mockRejectedValueOnce(refusal("backfill_changed"));
    await user.click(screen.getByRole("button", { name: "Estimate" }));
    await user.click(
      await screen.findByRole("button", { name: "Review and start" }),
    );
    dialog = await screen.findByTestId("start-backfill-dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Score 3 calls" }),
    );

    await waitFor(() =>
      expect(screen.getByTestId("backfill-notice")).toHaveFocus(),
    );
  });

  it("offers no form to a model an operator disabled, and still lists its backfills", async () => {
    mocks.list.mockResolvedValue({
      success: true,
      data: {
        items: [
          backfill({
            status: "completed",
            completed_at: "2026-11-23T10:05:00Z",
            done: 3,
          }),
        ],
        next_cursor: null,
      },
    });
    renderCard(candidate({ status: "disabled" }));

    expect(await screen.findByTestId("backfill-unavailable")).toHaveTextContent(
      "An operator disabled this model",
    );
    expect(screen.queryByTestId("backfill-form")).toBeNull();
    expect(await screen.findAllByTestId("backfill-row")).toHaveLength(1);
  });
});
