import {
  batchesGetQueryKey,
  batchesListInfiniteQueryKey,
  type CampaignOut,
  communicationsListInfiniteQueryKey,
  type ModelVersionOut,
  type ProductOut,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { BATCH_COLUMNS, BATCH_MAX_BYTES } from "@/lib/batches";
import { batch } from "@/test/batches";

const mocks = vi.hoisted(() => ({ upload: vi.fn(), push: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push }),
}));

function product(fields: Partial<ProductOut>): ProductOut {
  return {
    id: "p1",
    code: "gold-card",
    name: "Gold Card",
    description: "",
    is_archived: false,
    metadata: {},
    created_at: "2026-10-30T10:00:00Z",
    ...fields,
  };
}

function campaign(fields: Partial<CampaignOut>): CampaignOut {
  return {
    id: "c1",
    name: "Default",
    product_id: "p1",
    product_name: "Gold Card",
    is_default: true,
    status: "active",
    window_policy: "default",
    created_at: "2026-10-30T10:00:00Z",
    model_version: null,
    ...fields,
  };
}

function model(fields: Partial<ModelVersionOut>): ModelVersionOut {
  return {
    id: "m1",
    name: "baseline",
    label: "Baseline (TF-IDF)",
    kind: "baseline",
    version: "1",
    description: "",
    status: "active",
    is_default: true,
    prompt_styles: [],
    default_prompt_style: "",
    created_at: "2026-10-30T10:00:00Z",
    family: "baseline",
    owned: false,
    artifact_sha256: "",
    calibrated: false,
    ...fields,
  };
}

/** Only the products the form asks for: those not archived. */
const PRODUCTS = [
  product({}),
  product({ id: "p2", code: "platinum", name: "Platinum Card" }),
];
const CAMPAIGNS = [
  campaign({}),
  campaign({ id: "c2", name: "Q4 push", is_default: false }),
  // Records cannot go to a paused campaign, nor to an archived product's.
  campaign({ id: "c3", name: "Spring", status: "paused", is_default: false }),
  campaign({
    id: "c4",
    product_id: "p9",
    product_name: "Retired Card",
  }),
  campaign({
    id: "c5",
    product_id: "p2",
    product_name: "Platinum Card",
  }),
];
const MODELS = [
  model({}),
  model({
    id: "m2",
    name: "zeroshot",
    label: "Zero-shot NLI",
    kind: "zeroshot",
    is_default: false,
    prompt_styles: ["direct", "literal", "role"],
    default_prompt_style: "direct",
  }),
  model({ id: "m3", name: "legacy", label: "Legacy", status: "disabled" }),
  // A candidate never decides: no form offers it (ADR-0030).
  model({
    id: "m4",
    name: "demo-tfidf",
    label: "Demo TF-IDF",
    status: "candidate",
    is_default: false,
    owned: true,
  }),
];

// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  batchesUploadMutation: () => ({
    mutationFn: (options: unknown) => mocks.upload(options),
  }),
  campaignsListOptions: () => ({
    queryKey: ["campaigns"],
    queryFn: async () => ({ success: true, data: CAMPAIGNS }),
  }),
  productsListOptions: () => ({
    queryKey: ["products"],
    queryFn: async () => ({ success: true, data: PRODUCTS }),
  }),
  modelsListOptions: () => ({
    queryKey: ["models"],
    queryFn: async () => ({ success: true, data: MODELS }),
  }),
}));

import { BatchUploadForm } from "./batch-upload-form";

/** What the batches screen caches, and a list an upload does not change at once. */
const BATCHES_LIST = batchesListInfiniteQueryKey({
  query: { status: null, limit: 200 },
});
const COMMUNICATIONS = communicationsListInfiniteQueryKey({
  query: { status: null, customer: null, batch_id: null, limit: 50 },
});

const JSONL = `${JSON.stringify({ text: "Customer: yes", phone: "+91 98765 43210" })}\n`;

function batchFile(name = "calls.jsonl", contents = JSONL): File {
  return new File([contents], name, { type: "application/jsonl" });
}

function renderForm(canIngest = true) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  for (const key of [BATCHES_LIST, COMMUNICATIONS]) {
    client.setQueryData(key, { pages: [], pageParams: [] });
  }
  render(
    <QueryClientProvider client={client}>
      <BatchUploadForm canIngest={canIngest} />
    </QueryClientProvider>,
  );
  return client;
}

/** The labels of a select's options, in order. */
function options(select: HTMLElement): string[] {
  return within(select)
    .getAllByRole("option")
    .map((o) => o.textContent ?? "");
}

describe("BatchUploadForm", () => {
  beforeEach(() => {
    mocks.upload.mockReset();
    mocks.push.mockReset();
  });

  it("tells a member who may not ingest who uploads batches", () => {
    renderForm(false);

    expect(
      screen.getByText(/Batches are uploaded by owners, admins and analysts/),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("batch-upload-form")).toBeNull();
  });

  it("uploads the file with its name and defaults, then opens the batch it started", async () => {
    const started = batch({ id: "b7", status: "processing" });
    mocks.upload.mockResolvedValue({ success: true, data: started });
    const user = userEvent.setup();
    const client = renderForm();
    const file = batchFile();

    await user.upload(screen.getByLabelText("Batch file"), file);
    await user.type(screen.getByLabelText("Name (optional)"), " November ");
    await user.selectOptions(
      await screen.findByLabelText("Campaign"),
      await screen.findByRole("option", { name: "Gold Card · Q4 push" }),
    );
    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    await vi.waitFor(() =>
      expect(mocks.push).toHaveBeenCalledWith("/batches/b7"),
    );
    expect(mocks.upload).toHaveBeenCalledTimes(1);
    const sent = mocks.upload.mock.calls[0][0].body;
    // The very file chosen: a File has no own fields for a deep match to compare.
    expect(sent.file).toBe(file);
    // Empty defaults are left out: each record's campaign model scores, else the default.
    expect({ ...sent, file: undefined }).toEqual({
      file: undefined,
      name: "November",
      campaign_id: "c2",
      model: undefined,
      prompt_style: undefined,
    });
    // The list shows the new batch; the batch's page opens on what came back.
    expect(client.getQueryState(BATCHES_LIST)?.isInvalidated).toBe(true);
    expect(client.getQueryState(COMMUNICATIONS)?.isInvalidated).toBe(false);
    expect(
      client.getQueryData(batchesGetQueryKey({ path: { batch_id: "b7" } })),
    ).toEqual({ success: true, data: started });
  });

  it("starts afresh after an upload: going back to the page offers nothing to send again", async () => {
    mocks.upload.mockResolvedValue({
      success: true,
      data: batch({ id: "b7" }),
    });
    const user = userEvent.setup();
    renderForm();
    await user.upload(screen.getByLabelText("Batch file"), batchFile());
    await user.type(screen.getByLabelText("Name (optional)"), "November");
    await user.selectOptions(
      await screen.findByLabelText("Campaign"),
      await screen.findByRole("option", { name: "Gold Card · Q4 push" }),
    );

    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    await vi.waitFor(() =>
      expect(mocks.push).toHaveBeenCalledWith("/batches/b7"),
    );
    // Next keeps the page (Activity): back on it, the form is empty.
    expect(
      screen.getByLabelText<HTMLInputElement>("Batch file").files,
    ).toHaveLength(0);
    expect(screen.getByLabelText("Name (optional)")).toHaveValue("");
    expect(screen.getByLabelText("Campaign")).toHaveValue("");
    // Sending now asks for a file: none is held for a second upload.
    await user.click(screen.getByRole("button", { name: "Upload batch" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Choose a .jsonl, .csv or .zip file",
    );
    expect(mocks.upload).toHaveBeenCalledTimes(1);
  });

  it("offers the open campaigns, named with their products, and no default by choice", async () => {
    renderForm();
    const select = await screen.findByLabelText("Campaign");

    await screen.findByRole("option", { name: "Gold Card · Default" });
    expect(options(select)).toEqual([
      "None: each record names its own",
      "Gold Card · Default",
      "Gold Card · Q4 push",
      "Platinum Card · Default",
    ]);
    expect(select).toHaveValue("");
  });

  it("offers each record's campaign model first, then the active models as the score page does, and a chosen one's prompt styles", async () => {
    const user = userEvent.setup();
    renderForm();
    const select = await screen.findByLabelText("Model");

    await screen.findByRole("option", {
      name: "Baseline (TF-IDF) (baseline 1) (default)",
    });
    expect(options(select)).toEqual([
      "Each record's campaign model, else the default",
      "Baseline (TF-IDF) (baseline 1) (default)",
      "Zero-shot NLI (zeroshot 1)",
    ]);
    // No model named: a style belongs to a model chosen here.
    expect(screen.queryByLabelText("Prompt style")).toBeNull();
    expect(screen.getByTestId("model-hint")).toHaveTextContent(
      "A record that names no model is scored with the model its campaign's current policy version names, else the default.",
    );

    await user.selectOptions(select, "zeroshot");
    expect(screen.getByTestId("model-hint")).toHaveTextContent(
      "A record that names no model of its own is scored with Zero-shot NLI (zeroshot 1).",
    );
    const style = screen.getByLabelText("Prompt style");
    expect(options(style)).toEqual([
      "direct (default)",
      "direct",
      "literal",
      "role",
    ]);
    await user.selectOptions(style, "role");
    await user.upload(screen.getByLabelText("Batch file"), batchFile());
    mocks.upload.mockResolvedValue({ success: true, data: batch() });
    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    await vi.waitFor(() => expect(mocks.upload).toHaveBeenCalledTimes(1));
    expect(mocks.upload.mock.calls[0][0].body).toMatchObject({
      model: "zeroshot",
      prompt_style: "role",
    });
  });

  it("forgets the prompt style when another model is chosen", async () => {
    const user = userEvent.setup();
    renderForm();
    const select = await screen.findByLabelText("Model");
    await screen.findByRole("option", { name: "Zero-shot NLI (zeroshot 1)" });
    await user.selectOptions(select, "zeroshot");
    await user.selectOptions(screen.getByLabelText("Prompt style"), "literal");

    await user.selectOptions(select, "");
    await user.selectOptions(select, "zeroshot");

    expect(screen.getByLabelText("Prompt style")).toHaveValue("");
  });

  it("asks for a file before uploading", async () => {
    const user = userEvent.setup();
    renderForm();

    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Choose a .jsonl, .csv or .zip file",
    );
    expect(mocks.upload).not.toHaveBeenCalled();
  });

  it.each([
    [
      "a file of another kind",
      batchFile("calls.xlsx"),
      "Choose a .jsonl, .csv or .zip file",
    ],
    [
      "a file over 50 MiB",
      Object.defineProperty(batchFile("calls.zip"), "size", {
        value: BATCH_MAX_BYTES + 1,
      }),
      "The file exceeds 50 MiB",
    ],
  ])("refuses %s before sending it", async (_case, file, message) => {
    const user = userEvent.setup({ applyAccept: false });
    renderForm();

    await user.upload(screen.getByLabelText("Batch file"), file);
    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(mocks.upload).not.toHaveBeenCalled();
  });

  it("keeps a name within 200 characters", async () => {
    const user = userEvent.setup();
    renderForm();

    await user.upload(screen.getByLabelText("Batch file"), batchFile());
    await user.click(screen.getByLabelText("Name (optional)"));
    await user.paste("n".repeat(201));
    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "A name is at most 200 characters",
    );
    expect(mocks.upload).not.toHaveBeenCalled();
  });

  it("shows why the API could not read the file under the file", async () => {
    mocks.upload.mockRejectedValue({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "The header names unknown columns: colour",
        fields: [
          {
            field: "file",
            message: "The header names unknown columns: colour",
          },
        ],
      },
    });
    const user = userEvent.setup();
    const client = renderForm();

    await user.upload(
      screen.getByLabelText("Batch file"),
      batchFile("calls.csv", `${BATCH_COLUMNS.join(",")},colour\n`),
    );
    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The header names unknown columns: colour",
    );
    expect(screen.getByTestId("batch-upload-notice")).toBeEmptyDOMElement();
    // Nothing was stored.
    expect(mocks.push).not.toHaveBeenCalled();
    expect(client.getQueryState(BATCHES_LIST)?.isInvalidated).toBe(false);
  });

  it("shows any other refusal beside the button", async () => {
    mocks.upload.mockRejectedValue({
      success: false,
      error: {
        code: "not_found",
        title: "Not found",
        detail: "Campaign not found",
      },
    });
    const user = userEvent.setup();
    renderForm();

    await user.upload(screen.getByLabelText("Batch file"), batchFile());
    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    expect(
      await screen.findByText("Campaign not found", {
        selector: "[data-testid=batch-upload-notice]",
      }),
    ).toBeInTheDocument();
    expect(mocks.push).not.toHaveBeenCalled();
  });

  it("holds the file and the button while uploading", async () => {
    const pending = Promise.withResolvers<unknown>();
    mocks.upload.mockReturnValue(pending.promise);
    const user = userEvent.setup();
    renderForm();

    await user.upload(screen.getByLabelText("Batch file"), batchFile());
    await user.click(screen.getByRole("button", { name: "Upload batch" }));

    expect(
      await screen.findByRole("button", { name: "Uploading…" }),
    ).toBeDisabled();
    expect(screen.getByLabelText("Batch file")).toBeDisabled();

    pending.resolve({ success: true, data: batch({ id: "b8" }) });
    await vi.waitFor(() =>
      expect(mocks.push).toHaveBeenCalledWith("/batches/b8"),
    );
  });

  it("explains the format beside the file, with the CSV template", () => {
    renderForm();

    // The format's own test reads what it says and what the template holds.
    expect(screen.getByTestId("batch-format")).toBeVisible();
    expect(
      screen.getByRole("link", { name: "Download CSV template" }),
    ).toBeVisible();
  });
});
