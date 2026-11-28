import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh }) }));
const logout = vi.fn();
vi.mock("@/lib/auth/api", () => ({ logout: () => logout() }));

import { LogoutButton } from "./logout-button";

/** A client holding the signed-in user's data, as after browsing the app. */
function cachedClient(): QueryClient {
  const client = new QueryClient();
  client.setQueryData([{ _id: "apiKeysList" }], {
    data: [{ id: "k1", name: "CI pipeline" }],
  });
  return client;
}

describe("LogoutButton", () => {
  beforeEach(() => {
    push.mockReset();
    refresh.mockReset();
    logout.mockReset();
  });

  it("clears the cache once the session is gone, before leaving for sign-in", async () => {
    const client = cachedClient();
    let cachedWhileSigningOut: number | null = null;
    logout.mockImplementation(async () => {
      cachedWhileSigningOut = client.getQueryCache().getAll().length;
      return true;
    });
    let cachedWhenLeaving: number | null = null;
    push.mockImplementation(() => {
      cachedWhenLeaving = client.getQueryCache().getAll().length;
    });
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <LogoutButton />
      </QueryClientProvider>,
    );

    await user.click(screen.getByRole("button", { name: /sign out/i }));

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/login"));
    expect(refresh).toHaveBeenCalledTimes(1);
    // Kept while the request runs (the session still exists), gone before the next page.
    expect(cachedWhileSigningOut).toBe(1);
    expect(cachedWhenLeaving).toBe(0);
    expect(client.getQueryCache().getAll()).toHaveLength(0);
  });

  it("stays signed in, says so and can retry when sign-out fails", async () => {
    logout.mockResolvedValue(false);
    const client = cachedClient();
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={client}>
        <LogoutButton />
      </QueryClientProvider>,
    );

    await user.click(screen.getByRole("button", { name: /sign out/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /sign-out failed/i,
    );
    expect(push).not.toHaveBeenCalled();
    expect(refresh).not.toHaveBeenCalled();
    expect(client.getQueryCache().getAll()).toHaveLength(1);
    expect(screen.getByRole("button", { name: /sign out/i })).toBeEnabled();
  });
});
