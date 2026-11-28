import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh }) }));
const createOrg = vi.fn();
vi.mock("@intentguard/api-client", () => ({
  orgsCreateMutation: () => ({
    mutationFn: (options: unknown) => createOrg(options),
  }),
}));

import { CreateOrgForm } from "./create-org-form";

/** A client holding the previously active organization's lists. */
function cachedClient(): QueryClient {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  client.setQueryData([{ _id: "campaignsList", query: {} }], { data: [] });
  return client;
}

async function submit(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText(/organization name/i), "Acme");
  await user.type(screen.getByLabelText(/slug/i), "acme");
  await user.click(
    screen.getByRole("button", { name: /create organization/i }),
  );
}

describe("CreateOrgForm", () => {
  beforeEach(() => {
    push.mockReset();
    refresh.mockReset();
    createOrg.mockReset();
  });

  it("clears the cache before opening the new organization, which becomes active", async () => {
    createOrg.mockResolvedValue({
      success: true,
      data: { id: "o2", name: "Acme", slug: "acme" },
    });
    const client = cachedClient();
    let cachedWhenLeaving: number | null = null;
    push.mockImplementation(() => {
      cachedWhenLeaving = client.getQueryCache().getAll().length;
    });
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <CreateOrgForm />
      </QueryClientProvider>,
    );

    await submit(user);

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/dashboard"));
    expect(createOrg).toHaveBeenCalledWith(
      expect.objectContaining({ body: { name: "Acme", slug: "acme" } }),
    );
    expect(cachedWhenLeaving).toBe(0);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("keeps the cache when the organization is refused", async () => {
    createOrg.mockRejectedValue({
      success: false,
      error: {
        code: "conflict",
        title: "Conflict",
        detail: "That slug is taken",
        fields: [{ field: "slug", message: "That slug is taken" }],
      },
    });
    const client = cachedClient();
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <CreateOrgForm />
      </QueryClientProvider>,
    );

    await submit(user);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /slug is taken/i,
    );
    expect(client.getQueryCache().getAll()).toHaveLength(1);
    expect(push).not.toHaveBeenCalled();
  });
});
