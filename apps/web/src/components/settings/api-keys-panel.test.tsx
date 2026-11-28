import {
  type ApiKeyOut,
  auditEventsListInfiniteQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const listKeys = vi.fn();
const createKey = vi.fn();
const revokeKey = vi.fn();
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    apiKeysListOptions: () => ({
      queryKey: actual.apiKeysListQueryKey(),
      queryFn: () => listKeys(),
    }),
    apiKeysCreateMutation: () => ({
      mutationFn: (options: unknown) => createKey(options),
    }),
    apiKeysRevokeMutation: () => ({
      mutationFn: (options: unknown) => revokeKey(options),
    }),
  };
});

import { ApiKeysPanel } from "./api-keys-panel";

const KEY: ApiKeyOut = {
  id: "k-1",
  name: "CI pipeline",
  prefix: "ab12cd34",
  scopes: [],
  created_at: "2026-10-30T10:00:00Z",
  created_by: null,
  last_used_at: null,
  revoked_at: null,
};

/** The settings audit log, cached from an earlier visit. */
const AUDIT_LOG = auditEventsListInfiniteQueryKey({
  query: { action: null, subject_type: null, limit: 50 },
});

function renderPanel(canManage: boolean) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  client.setQueryData(AUDIT_LOG, { pages: [], pageParams: [] });
  render(
    <QueryClientProvider client={client}>
      <ApiKeysPanel canManage={canManage} />
    </QueryClientProvider>,
  );
  return client;
}

describe("ApiKeysPanel", () => {
  beforeEach(() => {
    listKeys.mockReset();
    listKeys.mockResolvedValue({ success: true, data: [KEY] });
    createKey.mockReset();
    revokeKey.mockReset();
  });

  it("refetches the keys and marks the audit log stale after creating a key", async () => {
    createKey.mockResolvedValue({
      success: true,
      data: { ...KEY, secret: "ig_ab12cd34_s3cret" }, // gitleaks:allow (made up)
    });
    const user = userEvent.setup();
    const client = renderPanel(true);
    await screen.findByText("CI pipeline");

    await user.type(screen.getByLabelText(/^name/i), "Nightly import");
    await user.click(screen.getByRole("button", { name: /create key/i }));

    expect(await screen.findByTestId("api-key-secret")).toHaveTextContent(
      "ig_ab12cd34_s3cret",
    );
    await vi.waitFor(() => expect(listKeys).toHaveBeenCalledTimes(2));
    expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(true);
  });

  it("marks the audit log stale after revoking a key", async () => {
    revokeKey.mockResolvedValue(undefined);
    const user = userEvent.setup();
    const client = renderPanel(true);

    await user.click(await screen.findByRole("button", { name: "Revoke" }));

    await vi.waitFor(() =>
      expect(client.getQueryState(AUDIT_LOG)?.isInvalidated).toBe(true),
    );
    expect(revokeKey).toHaveBeenCalledWith(
      expect.objectContaining({ path: { api_key_id: KEY.id } }),
    );
  });

  it("never asks for the keys without api_keys.manage, and says who manages them", async () => {
    renderPanel(false);

    expect(await screen.findByText("API keys")).toBeInTheDocument();
    // Listing keys needs api_keys.manage: the request could only be refused.
    expect(listKeys).not.toHaveBeenCalled();
    expect(
      screen.getByText(/managed by owners and admins/i),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("api-keys-list")).toBeNull();
    expect(screen.queryByRole("button", { name: /create key/i })).toBeNull();
  });

  it("lists the keys for a member who manages them", async () => {
    renderPanel(true);

    expect(await screen.findByText("CI pipeline")).toBeInTheDocument();
    expect(listKeys).toHaveBeenCalledTimes(1);
    expect(
      screen.getByRole("button", { name: /create key/i }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Revoke" })).toBeInTheDocument();
  });
});
