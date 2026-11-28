import {
  auditEventsListQueryKey,
  client as sharedClient,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const sdk = vi.hoisted(() => ({
  decisions: vi.fn(),
  customerStatus: vi.fn(),
  contactAttempts: vi.fn(),
}));
const saved = vi.hoisted(() => ({ saveBlob: vi.fn() }));

// The real client and key helpers stay: only the three downloads are watched.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  exportsDecisions: sdk.decisions,
  exportsCustomerStatus: sdk.customerStatus,
  exportsContactAttempts: sdk.contactAttempts,
}));
// jsdom cannot save a file: the name and the blob it was handed are checked instead.
vi.mock("@/lib/download", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/download")>()),
  saveBlob: saved.saveBlob,
}));

import { ExportMenu } from "./export-menu";

const STAMP = "lab-20261101T100000Z";
const STATUS_CAPTION =
  "One row per customer and campaign, with the customer's name.";

/** What the SDK resolves a download to: the file, under the name the API gave it. */
function file(name: string | null, body = "mid\nMID-000007\n") {
  const blob = new Blob([body], { type: "text/csv" });
  return {
    data: blob,
    request: new Request("http://localhost/api/v1/exports/x"),
    response: new Response(
      body,
      name === null
        ? {}
        : {
            headers: {
              "Content-Disposition": `attachment; filename="${name}"`,
            },
          },
    ),
  };
}

/** What the SDK resolves a refused download to: the API's problem and its response. */
function refusal(
  status: number,
  problem: { code: string; title: string; detail: string | null },
  headers: Record<string, string> = {},
) {
  const body = {
    success: false,
    data: null,
    error: { ...problem, fields: [] },
    meta: { request_id: "req-1" },
  };
  return {
    data: undefined,
    error: body,
    request: new Request("http://localhost/api/v1/exports/x"),
    response: Response.json(body, { status, headers }),
  };
}

function renderMenu(menu: ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>{menu}</QueryClientProvider>,
  );
  return queryClient;
}

function statusMenu() {
  return (
    <ExportMenu
      kind="customer-status"
      filters={{ campaign_id: "c1", status: "interested" }}
      caption={STATUS_CAPTION}
    />
  );
}

/**
 * Opens the menu and chooses `format`, within the group labelled `group` when
 * given. The button is awaited: after a download it reads "Exporting…" until
 * the mutation has settled, a task after the file was saved.
 */
async function choose(
  user: ReturnType<typeof userEvent.setup>,
  format: "CSV" | "JSONL",
  group?: string,
) {
  await user.click(await screen.findByRole("button", { name: "Export" }));
  const menu = await screen.findByRole("menu");
  const scope = group ? within(menu).getByRole("group", { name: group }) : menu;
  await user.click(within(scope).getByRole("menuitem", { name: format }));
}

describe("ExportMenu", () => {
  beforeEach(() => {
    for (const download of Object.values(sdk)) {
      download.mockReset();
    }
    saved.saveBlob.mockReset();
  });

  it("downloads nothing until a format is chosen", async () => {
    const user = userEvent.setup();
    renderMenu(statusMenu());
    expect(screen.queryByRole("menu")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Export" }));

    const menu = await screen.findByRole("menu");
    expect(
      within(menu)
        .getAllByRole("menuitem")
        .map((item) => item.textContent),
    ).toEqual(["CSV", "JSONL"]);
    // The menu says what the file holds.
    expect(menu).toHaveAccessibleDescription(STATUS_CAPTION);
    for (const download of Object.values(sdk)) {
      expect(download).not.toHaveBeenCalled();
    }
    expect(saved.saveBlob).not.toHaveBeenCalled();
  });

  it.each([
    ["CSV", "csv"],
    ["JSONL", "jsonl"],
  ] as const)("downloads the status rows of the panel's filters as %s, through the shared client, as a blob", async (label, format) => {
    const name = `intentguard-customer-status-${STAMP}.${format}`;
    const answer = file(name);
    sdk.customerStatus.mockResolvedValue(answer);
    const user = userEvent.setup();
    renderMenu(statusMenu());

    await choose(user, label);

    await vi.waitFor(() =>
      expect(saved.saveBlob).toHaveBeenCalledWith(answer.data, name),
    );
    expect(sdk.customerStatus).toHaveBeenCalledOnce();
    expect(sdk.customerStatus).toHaveBeenCalledWith({
      client: sharedClient,
      query: { campaign_id: "c1", status: "interested", format },
      parseAs: "blob",
    });
    expect(sdk.decisions).not.toHaveBeenCalled();
    expect(sdk.contactAttempts).not.toHaveBeenCalled();
  });

  it("downloads the attempts of the chosen campaign from the contact-attempt export", async () => {
    const name = `intentguard-contact-attempts-${STAMP}.csv`;
    const answer = file(name);
    sdk.contactAttempts.mockResolvedValue(answer);
    const user = userEvent.setup();
    renderMenu(
      <ExportMenu
        kind="contact-attempts"
        filters={{ campaign_id: "c2" }}
        caption="Every attempt of the selected campaign."
      />,
    );

    await choose(user, "CSV");

    await vi.waitFor(() =>
      expect(saved.saveBlob).toHaveBeenCalledWith(answer.data, name),
    );
    expect(sdk.contactAttempts).toHaveBeenCalledWith({
      client: sharedClient,
      query: { campaign_id: "c2", format: "csv" },
      parseAs: "blob",
    });
    expect(sdk.customerStatus).not.toHaveBeenCalled();
  });

  it("offers each variant under its label, each with its own filters on top of the panel's", async () => {
    sdk.decisions.mockImplementation(async ({ query }) =>
      file(`intentguard-decisions-${STAMP}.${query.format}`),
    );
    const user = userEvent.setup();
    renderMenu(
      <ExportMenu
        kind="decisions"
        filters={{ campaign_id: "c1" }}
        variants={[
          { label: "Current decisions", filters: { current_only: true } },
          { label: "All versions", filters: { current_only: false } },
        ]}
        caption="Decisions of the selected campaign."
      />,
    );

    await choose(user, "CSV", "Current decisions");
    await vi.waitFor(() => expect(saved.saveBlob).toHaveBeenCalledOnce());
    await choose(user, "JSONL", "All versions");
    await vi.waitFor(() => expect(saved.saveBlob).toHaveBeenCalledTimes(2));

    expect(sdk.decisions.mock.calls.map(([options]) => options)).toEqual([
      {
        client: sharedClient,
        query: { campaign_id: "c1", current_only: true, format: "csv" },
        parseAs: "blob",
      },
      {
        client: sharedClient,
        query: { campaign_id: "c1", current_only: false, format: "jsonl" },
        parseAs: "blob",
      },
    ]);
    expect(saved.saveBlob.mock.calls.map(([, name]) => name)).toEqual([
      `intentguard-decisions-${STAMP}.csv`,
      `intentguard-decisions-${STAMP}.jsonl`,
    ]);
  });

  it("names the file after its kind and format when the response names none", async () => {
    const answer = file(null);
    sdk.customerStatus.mockResolvedValue(answer);
    const user = userEvent.setup();
    renderMenu(statusMenu());

    await choose(user, "JSONL");

    await vi.waitFor(() =>
      expect(saved.saveBlob).toHaveBeenCalledWith(
        answer.data,
        "intentguard-customer-status.jsonl",
      ),
    );
  });

  it("says it is exporting, and takes no other choice, until the file arrives", async () => {
    let deliver: (value: ReturnType<typeof file>) => void = () => undefined;
    sdk.customerStatus.mockReturnValue(
      new Promise((resolve) => {
        deliver = resolve;
      }),
    );
    const user = userEvent.setup();
    renderMenu(statusMenu());

    await choose(user, "CSV");

    const pending = await screen.findByRole("button", { name: "Exporting…" });
    expect(pending).toBeDisabled();
    deliver(file(`intentguard-customer-status-${STAMP}.csv`));
    expect(await screen.findByRole("button", { name: "Export" })).toBeEnabled();
    expect(saved.saveBlob).toHaveBeenCalledOnce();
  });

  it("marks the audit trail stale once a file is downloaded: the API recorded the download", async () => {
    sdk.customerStatus.mockResolvedValue(
      file(`intentguard-customer-status-${STAMP}.csv`),
    );
    const user = userEvent.setup();
    const queryClient = renderMenu(statusMenu());
    const trail = auditEventsListQueryKey({ query: { limit: 50 } });
    queryClient.setQueryData(trail, { data: null });

    await choose(user, "CSV");

    await vi.waitFor(() =>
      expect(queryClient.getQueryState(trail)?.isInvalidated).toBe(true),
    );
  });

  it("shows the API's problem when the export is too large, and saves nothing", async () => {
    const detail =
      "The customer-status export has more than 50,000 rows; narrow the filters";
    sdk.customerStatus.mockResolvedValue(
      refusal(422, {
        code: "export_too_large",
        title: "Export too large",
        detail,
      }),
    );
    const user = userEvent.setup();
    const queryClient = renderMenu(statusMenu());
    const trail = auditEventsListQueryKey({ query: { limit: 50 } });
    queryClient.setQueryData(trail, { data: null });

    await choose(user, "CSV");

    expect(await screen.findByRole("alert")).toHaveTextContent(detail);
    expect(saved.saveBlob).not.toHaveBeenCalled();
    // A refused export writes nothing, so the trail stays as it was.
    expect(queryClient.getQueryState(trail)?.isInvalidated).toBe(false);
    // The member can narrow the filters and try again.
    expect(screen.getByRole("button", { name: "Export" })).toBeEnabled();
  });

  it("asks a member who has downloaded too much to come back when the API takes exports again", async () => {
    sdk.customerStatus.mockResolvedValue(
      refusal(
        429,
        { code: "rate_limited", title: "Too many requests", detail: null },
        { "Retry-After": "700" },
      ),
    );
    const user = userEvent.setup();
    renderMenu(statusMenu());

    await choose(user, "CSV");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too many exports for now. Try again in 12 minutes.",
    );
    expect(saved.saveBlob).not.toHaveBeenCalled();
  });

  it("clears the problem when the next export starts", async () => {
    sdk.customerStatus
      .mockResolvedValueOnce(
        refusal(422, {
          code: "export_too_large",
          title: "Export too large",
          detail: "Narrow the filters",
        }),
      )
      .mockResolvedValueOnce(file(`intentguard-customer-status-${STAMP}.csv`));
    const user = userEvent.setup();
    renderMenu(statusMenu());

    await choose(user, "CSV");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Narrow the filters",
    );
    await choose(user, "CSV");

    await vi.waitFor(() => expect(saved.saveBlob).toHaveBeenCalledOnce());
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
