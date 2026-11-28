import {
  communicationsListInfiniteQueryKey,
  customersListInfiniteQueryKey,
  identityConflictsListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
const resolve = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  customersResolveMutation: () => ({
    mutationFn: (options: unknown) => resolve(options),
  }),
}));

import { CustomerResolveForm } from "./customer-resolve-form";

function newClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
}

function wrap(children: ReactNode, client: QueryClient = newClient()) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** Every customer list variant a screen may have cached: plain and searched. */
const CUSTOMER_LISTS = [
  customersListInfiniteQueryKey({ query: { q: null, limit: 50 } }),
  customersListInfiniteQueryKey({ query: { q: "asha", limit: 50 } }),
];
const OPEN_CONFLICTS = identityConflictsListQueryKey({
  query: { status: "open" },
});
const COMMUNICATIONS = communicationsListInfiniteQueryKey({
  query: { status: null, customer: null, limit: 50 },
});

function seeded(): QueryClient {
  const client = newClient();
  for (const key of [...CUSTOMER_LISTS, OPEN_CONFLICTS, COMMUNICATIONS]) {
    client.setQueryData(key, { data: null });
  }
  return client;
}

function invalidated(client: QueryClient, key: readonly unknown[]) {
  return client.getQueryState(key)?.isInvalidated;
}

describe("CustomerResolveForm", () => {
  beforeEach(() => {
    push.mockReset();
    resolve.mockReset();
  });

  it("requires a phone or an email before calling the API", async () => {
    const user = userEvent.setup();
    render(wrap(<CustomerResolveForm />));
    await user.type(screen.getByLabelText(/full name/i), "Asha");
    await user.click(screen.getByRole("button", { name: /add customer/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /phone number .* or an email/i,
    );
    expect(resolve).not.toHaveBeenCalled();
  });

  it("navigates to the resolved customer", async () => {
    resolve.mockResolvedValue({
      success: true,
      data: { status: "matched", customer: { mid: "MID-000007" } },
    });
    const user = userEvent.setup();
    render(wrap(<CustomerResolveForm />));
    await user.type(screen.getByLabelText(/phone/i), "+91 98765 43210");
    await user.click(screen.getByRole("button", { name: /add customer/i }));
    await vi.waitFor(() =>
      expect(push).toHaveBeenCalledWith("/customers/MID-000007"),
    );
    expect(resolve).toHaveBeenCalledWith(
      expect.objectContaining({
        body: {
          phone: "+91 98765 43210",
          email: null,
          full_name: "",
          address: "",
        },
      }),
    );
    expect(screen.getByTestId("customer-notice")).toHaveTextContent(
      /matched existing customer MID-000007/i,
    );
  });

  it("shows an identity conflict from the API, with the id it was recorded under", async () => {
    resolve.mockRejectedValue({
      success: false,
      error: {
        code: "identity_conflict",
        title: "Identity conflict",
        detail: "The phone and the email belong to different customers",
        instance: "/api/v1/identity-conflicts/conflict-7",
      },
    });
    const user = userEvent.setup();
    render(wrap(<CustomerResolveForm />));
    await user.type(screen.getByLabelText(/email/i), "a@example.com");
    await user.click(screen.getByRole("button", { name: /add customer/i }));
    await vi.waitFor(() =>
      expect(screen.getByTestId("customer-notice")).toHaveTextContent(
        "The phone and the email belong to different customers (identity conflict conflict-7)",
      ),
    );
    expect(push).not.toHaveBeenCalled();
  });

  it("marks every cached customer list stale before opening the new customer", async () => {
    resolve.mockResolvedValue({
      success: true,
      data: { status: "new", customer: { mid: "MID-000008" } },
    });
    const client = seeded();
    let staleWhenLeaving: (boolean | undefined)[] = [];
    push.mockImplementation(() => {
      staleWhenLeaving = CUSTOMER_LISTS.map((key) => invalidated(client, key));
    });
    const user = userEvent.setup();
    render(wrap(<CustomerResolveForm />, client));
    await user.type(screen.getByLabelText(/phone/i), "+91 98765 43210");
    await user.click(screen.getByRole("button", { name: /add customer/i }));

    await vi.waitFor(() =>
      expect(push).toHaveBeenCalledWith("/customers/MID-000008"),
    );
    expect(staleWhenLeaving).toEqual([true, true]);
    expect(invalidated(client, OPEN_CONFLICTS)).toBe(false);
    expect(invalidated(client, COMMUNICATIONS)).toBe(false);
  });

  it("marks the open identity conflicts stale when the API records one", async () => {
    resolve.mockRejectedValue({
      success: false,
      error: {
        code: "identity_conflict",
        title: "Identity conflict",
        detail: "The phone and the email belong to different customers",
      },
    });
    const client = seeded();
    const user = userEvent.setup();
    render(wrap(<CustomerResolveForm />, client));
    await user.type(screen.getByLabelText(/phone/i), "+91 98765 43210");
    await user.type(screen.getByLabelText(/email/i), "a@example.com");
    await user.click(screen.getByRole("button", { name: /add customer/i }));

    await vi.waitFor(() =>
      expect(screen.getByTestId("customer-notice")).toHaveTextContent(
        /different customers/i,
      ),
    );
    expect(invalidated(client, OPEN_CONFLICTS)).toBe(true);
    // Nothing else was written.
    for (const key of CUSTOMER_LISTS) {
      expect(invalidated(client, key)).toBe(false);
    }
  });
});
