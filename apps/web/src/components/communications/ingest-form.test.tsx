import {
  apiKeysListQueryKey,
  campaignsListQueryKey,
  communicationsListInfiniteQueryKey,
  customerStatusListInfiniteQueryKey,
  customerStatusSummaryQueryKey,
  customersListInfiniteQueryKey,
  dashboardActivityQueryKey,
  dashboardResultsInfiniteQueryKey,
  dashboardScoreDistributionQueryKey,
  dashboardSummaryQueryKey,
  decisionsListQueryKey,
  identityConflictsListQueryKey,
  reviewsQueueConflictsInfiniteQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
const extract = vi.fn();
const upload = vi.fn();
const create = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  communicationsExtractMutation: () => ({
    mutationFn: (options: unknown) => extract(options),
  }),
  communicationsUploadMutation: () => ({
    mutationFn: (options: unknown) => upload(options),
  }),
  communicationsCreateMutation: () => ({
    mutationFn: (options: unknown) => create(options),
  }),
  productsListOptions: () => ({
    queryKey: ["products"],
    queryFn: async () => ({
      data: [
        { id: "p1", code: "gold-card", name: "Gold Card", is_archived: false },
      ],
    }),
  }),
  modelsListOptions: () => ({
    queryKey: ["models"],
    queryFn: async () => ({
      data: [
        {
          id: "m1",
          name: "baseline",
          version: "1.0",
          label: "Baseline (TF-IDF)",
          status: "active",
          is_default: true,
          prompt_styles: [],
          default_prompt_style: "",
        },
        {
          id: "m2",
          name: "zeroshot",
          version: "1.0",
          label: "Zero-shot NLI",
          status: "active",
          is_default: false,
          prompt_styles: ["direct", "literal", "role"],
          default_prompt_style: "direct",
        },
        // A candidate never decides: no form offers it (ADR-0030).
        {
          id: "m3",
          name: "demo-tfidf",
          version: "wts-train-1",
          label: "Demo TF-IDF",
          status: "candidate",
          is_default: false,
          prompt_styles: [],
          default_prompt_style: "",
        },
      ],
    }),
  }),
  // The products' campaigns, with the model each one's current policy names.
  campaignsListOptions: () => ({
    queryKey: ["campaigns"],
    queryFn: async () => ({
      data: [
        {
          id: "c1",
          product_id: "p1",
          product_name: "Gold Card",
          name: "Default",
          is_default: true,
          status: "active",
          model_version: {
            id: "m4",
            name: "acme-tfidf",
            version: "v2",
            kind: "linear",
          },
        },
      ],
    }),
  }),
}));

import { IngestForm } from "./ingest-form";

function newClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
}

function wrap(children: ReactNode, client: QueryClient = newClient()) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** The keys the communications, customers, dashboard and status screens cache. */
const CHANGED_BY_AN_UPLOAD = [
  communicationsListInfiniteQueryKey({
    query: { status: null, customer: null, limit: 50 },
  }),
  customersListInfiniteQueryKey({ query: { q: null, limit: 50 } }),
  decisionsListQueryKey({ query: {} }),
  dashboardSummaryQueryKey({ query: {} }),
  dashboardSummaryQueryKey({ query: { campaign_id: "c1" } }),
  dashboardActivityQueryKey({ query: { days: 14 } }),
  dashboardScoreDistributionQueryKey({ query: {} }),
  dashboardResultsInfiniteQueryKey({ query: { limit: 50 } }),
  // A stored call leaves the pair awaiting a decision until it is scored.
  customerStatusListInfiniteQueryKey({
    query: { status: null, campaign_id: null, limit: 50 },
  }),
  customerStatusSummaryQueryKey({ query: {} }),
];
/** Read elsewhere, but an upload changes neither. */
const UNCHANGED = [campaignsListQueryKey({ query: {} }), apiKeysListQueryKey()];
const OPEN_CONFLICTS = identityConflictsListQueryKey({
  query: { status: "open" },
});
/** The queue's conflicts tab, where a recorded conflict waits for a verdict. */
const CONFLICTS_TAB = reviewsQueueConflictsInfiniteQueryKey({
  query: { assignee: "any", overdue: null, q: null, limit: 50 },
});

function seed(client: QueryClient, keys: readonly (readonly unknown[])[]) {
  for (const key of keys) {
    client.setQueryData(key, { data: null });
  }
}

function invalidated(client: QueryClient, key: readonly unknown[]) {
  return client.getQueryState(key)?.isInvalidated;
}

/** Pastes a transcript for an identified customer and submits it. */
async function submitPastedCall(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByRole("option", { name: /gold card/i });
  await screen.findByRole("option", { name: /baseline/i });
  await user.selectOptions(screen.getByLabelText(/^product/i), "gold-card");
  await user.type(screen.getByLabelText(/^phone/i), "+91 98765 43210");
  await user.type(
    screen.getByLabelText(/or paste the transcript/i),
    "Customer: Yes, send me the details",
  );
  await user.click(
    screen.getByRole("button", { name: /score the communication/i }),
  );
}

const TEXT =
  "Customer Name: Asha\n---\nAgent: Hi\nCustomer: Yes, send me the details";

describe("IngestForm", () => {
  beforeEach(() => {
    push.mockReset();
    extract.mockReset();
    upload.mockReset();
    create.mockReset();
  });

  it("requires a transcript and a product before uploading", async () => {
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await screen.findByRole("option", { name: /gold card/i });
    await user.type(screen.getByLabelText(/^phone/i), "+91 98765 43210");
    await user.click(
      screen.getByRole("button", { name: /score the communication/i }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /choose a product/i,
    );
    expect(upload).not.toHaveBeenCalled();
  });

  it("previews a chosen file, prefills the fields and uploads with wait", async () => {
    extract.mockResolvedValue({
      success: true,
      data: {
        fields: {
          customer_name: { value: "Asha", found: true },
          customer_phone: { value: "+91 98765 43210", found: true },
          customer_email: { value: null, found: false },
          product_id: { value: "gold-card", found: true },
          date_of_call: { value: "2026-10-17", found: true },
        },
        missing: ["customer_email"],
        scope: "customer",
        customer_turns: 1,
        body_chars: 40,
      },
    });
    upload.mockResolvedValue({
      success: true,
      data: { communication: { id: "c-1", status: "scored" } },
    });
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await screen.findByRole("option", { name: /gold card/i });
    const file = new File([TEXT], "call.txt", { type: "text/plain" });
    await user.upload(screen.getByLabelText(/transcript file/i), file);
    expect(await screen.findByTestId("extract-preview")).toHaveTextContent(
      /customer name: Asha/i,
    );
    expect(screen.getByLabelText(/^phone/i)).toHaveValue("+91 98765 43210");
    expect(screen.getByLabelText(/date of call/i)).toHaveValue("2026-10-17");
    expect(screen.getByLabelText(/^product/i)).toHaveValue("gold-card");

    await user.click(
      screen.getByRole("button", { name: /score the communication/i }),
    );
    await vi.waitFor(() =>
      expect(push).toHaveBeenCalledWith("/communications/c-1"),
    );
    expect(upload).toHaveBeenCalledWith(
      expect.objectContaining({
        query: { wait: 8 },
        body: expect.objectContaining({
          file,
          product_code: "gold-card",
          // None named: the campaign's model scores (ADR-0030).
          model: undefined,
          prompt_style: undefined,
          phone: "+91 98765 43210",
          full_name: "Asha",
          date_of_call: "2026-10-17",
        }),
      }),
    );
  });

  it("marks every list and dashboard query an upload changes stale, before opening the call", async () => {
    extract.mockResolvedValue({ success: true, data: null });
    upload.mockResolvedValue({
      success: true,
      data: { communication: { id: "c-1", status: "pending" } },
    });
    const client = newClient();
    seed(client, [...CHANGED_BY_AN_UPLOAD, ...UNCHANGED, OPEN_CONFLICTS]);
    let staleWhenLeaving: (boolean | undefined)[] = [];
    push.mockImplementation(() => {
      staleWhenLeaving = CHANGED_BY_AN_UPLOAD.map((key) =>
        invalidated(client, key),
      );
    });
    const user = userEvent.setup();
    render(wrap(<IngestForm />, client));

    await submitPastedCall(user);

    await vi.waitFor(() =>
      expect(push).toHaveBeenCalledWith("/communications/c-1"),
    );
    expect(staleWhenLeaving).toEqual(CHANGED_BY_AN_UPLOAD.map(() => true));
    for (const key of [...UNCHANGED, OPEN_CONFLICTS]) {
      expect(invalidated(client, key)).toBe(false);
    }
  });

  it("marks the open identity conflicts stale when the API records one, and names it", async () => {
    extract.mockResolvedValue({ success: true, data: null });
    upload.mockRejectedValue({
      success: false,
      error: {
        code: "identity_conflict",
        title: "Identity conflict",
        detail:
          "The phone and the email belong to different customers; flagged for review, nothing recorded",
        instance: "/api/v1/identity-conflicts/conflict-7",
      },
    });
    const client = newClient();
    seed(client, [...CHANGED_BY_AN_UPLOAD, OPEN_CONFLICTS, CONFLICTS_TAB]);
    const user = userEvent.setup();
    render(wrap(<IngestForm />, client));

    await submitPastedCall(user);

    await vi.waitFor(() =>
      expect(screen.getByTestId("ingest-notice")).toHaveTextContent(
        /different customers/i,
      ),
    );
    expect(invalidated(client, CONFLICTS_TAB)).toBe(true);
    // The conflict's id, from the problem's instance: the record a reviewer
    // decides, linked to its page.
    expect(screen.getByTestId("ingest-notice")).toHaveTextContent(
      "(identity conflict conflict-7)",
    );
    expect(
      within(screen.getByTestId("ingest-notice")).getByRole("link", {
        name: "identity conflict conflict-7",
      }),
    ).toHaveAttribute("href", "/review/conflicts/conflict-7");
    expect(invalidated(client, OPEN_CONFLICTS)).toBe(true);
    // Nothing else was written.
    for (const key of CHANGED_BY_AN_UPLOAD) {
      expect(invalidated(client, key)).toBe(false);
    }
    expect(push).not.toHaveBeenCalled();
  });

  it("leaves the conflicts alone for other refusals", async () => {
    extract.mockResolvedValue({ success: true, data: null });
    upload.mockRejectedValue({
      success: false,
      error: {
        code: "conflict",
        title: "Conflict",
        detail: "The campaign is paused",
      },
    });
    const client = newClient();
    seed(client, [OPEN_CONFLICTS]);
    const user = userEvent.setup();
    render(wrap(<IngestForm />, client));

    await submitPastedCall(user);

    await vi.waitFor(() =>
      expect(screen.getByTestId("ingest-notice")).toHaveTextContent(
        /campaign is paused/i,
      ),
    );
    expect(invalidated(client, OPEN_CONFLICTS)).toBe(false);
    // No conflict was recorded, so the notice links to none.
    expect(
      within(screen.getByTestId("ingest-notice")).queryByRole("link"),
    ).toBeNull();
  });

  it("offers the campaign's model first, then the active models, never a candidate", async () => {
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await screen.findByRole("option", { name: /zero-shot/i });
    const select = screen.getByLabelText(/^model/i);

    expect(select).toHaveValue("");
    expect(
      within(select)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual([
      "The campaign's model",
      "Baseline (TF-IDF) (baseline 1.0) (default)",
      "Zero-shot NLI (zeroshot 1.0)",
    ]);
    expect(screen.getByTestId("model-hint")).toHaveTextContent(
      /default campaign names in its current policy version/,
    );

    // The chosen product's default campaign names its model.
    await screen.findByRole("option", { name: /gold card/i });
    await user.selectOptions(screen.getByLabelText(/^product/i), "gold-card");
    await vi.waitFor(() =>
      expect(screen.getByTestId("model-hint")).toHaveTextContent(
        "Gold Card · Default scores with acme-tfidf v2.",
      ),
    );
  });

  it("names a model only when one is chosen, with its prompt style", async () => {
    extract.mockResolvedValue({ success: true, data: null });
    upload.mockResolvedValue({
      success: true,
      data: { communication: { id: "c-1", status: "pending" } },
    });
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await screen.findByRole("option", { name: /zero-shot/i });
    await user.selectOptions(screen.getByLabelText(/^model/i), "zeroshot");
    await user.selectOptions(
      await screen.findByLabelText(/prompt style/i),
      "role",
    );
    // A model chosen here scores the call: the campaign's is not named.
    expect(screen.queryByTestId("model-hint")).toBeNull();

    await submitPastedCall(user);

    await vi.waitFor(() => expect(upload).toHaveBeenCalledTimes(1));
    expect(upload.mock.calls[0][0].body).toMatchObject({
      model: "zeroshot",
      prompt_style: "role",
    });
  });

  it("forgets the prompt style when the campaign's model is chosen again", async () => {
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await screen.findByRole("option", { name: /zero-shot/i });
    const select = screen.getByLabelText(/^model/i);
    await user.selectOptions(select, "zeroshot");
    await user.selectOptions(screen.getByLabelText(/prompt style/i), "role");

    await user.selectOptions(select, "");

    expect(screen.queryByLabelText(/prompt style/i)).toBeNull();
    await user.selectOptions(select, "zeroshot");
    expect(screen.getByLabelText(/prompt style/i)).toHaveValue("");
  });

  it("shows prompt styles only for models that have them", async () => {
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await screen.findByRole("option", { name: /zero-shot/i });
    expect(screen.queryByLabelText(/prompt style/i)).toBeNull();
    await user.selectOptions(screen.getByLabelText(/^model/i), "zeroshot");
    expect(await screen.findByLabelText(/prompt style/i)).toBeInTheDocument();
  });
});
