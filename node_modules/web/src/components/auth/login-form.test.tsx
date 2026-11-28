import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
const refresh = vi.fn();
let nextParam: string | null = null;
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, refresh }),
  useSearchParams: () => ({ get: () => nextParam }),
}));
const login = vi.fn();
vi.mock("@/lib/auth/api", () => ({
  login: (...args: unknown[]) => login(...args),
  pendingFlows: (error: unknown) =>
    (
      (error as { data?: { flows?: { id: string; is_pending?: boolean }[] } })
        ?.data?.flows ?? []
    )
      .filter((f) => f.is_pending)
      .map((f) => f.id),
}));

import { LoginForm } from "./login-form";

/** A client still holding what an earlier user of this tab looked at. */
function cachedClient(): QueryClient {
  const client = new QueryClient();
  client.setQueryData([{ _id: "customersList", query: { q: null } }], {
    data: { items: [{ mid: "MID-000001" }], next_cursor: null },
  });
  return client;
}

function renderForm(client: QueryClient = cachedClient()) {
  render(
    <QueryClientProvider client={client}>
      <LoginForm />
    </QueryClientProvider>,
  );
  return client;
}

async function signIn(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText(/email/i), "a@example.com");
  await user.type(screen.getByLabelText(/password/i), "correct-horse-battery");
  await user.click(screen.getByRole("button", { name: /sign in/i }));
}

describe("LoginForm", () => {
  beforeEach(() => {
    nextParam = null;
    push.mockReset();
    refresh.mockReset();
    login.mockReset();
  });

  it("validates before calling the API", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.type(screen.getByLabelText(/email/i), "not-an-email");
    await user.type(screen.getByLabelText(/password/i), "short");
    await user.click(screen.getByRole("button", { name: /sign in/i }));
    const alerts = await screen.findAllByRole("alert");
    expect(alerts.map((a) => a.textContent)).toEqual([
      "Enter a valid email address",
      "Passwords are at least 12 characters",
    ]);
    expect(login).not.toHaveBeenCalled();
  });

  it("redirects to a safe next url after a successful login", async () => {
    login.mockResolvedValue({ ok: true, data: {} });
    const user = userEvent.setup();
    nextParam = "//evil.example";
    renderForm();
    await user.type(screen.getByLabelText(/email/i), "a@example.com");
    await user.type(
      screen.getByLabelText(/password/i),
      "correct-horse-battery",
    );
    await user.click(screen.getByRole("button", { name: /sign in/i }));
    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/dashboard"));
    expect(login).toHaveBeenCalledWith(
      "a@example.com",
      "correct-horse-battery",
    );
  });

  it("refuses a backslash next url, which browsers read as another host", async () => {
    login.mockResolvedValue({ ok: true, data: {} });
    const user = userEvent.setup();
    nextParam = "/\\evil.example";
    renderForm();
    await user.type(screen.getByLabelText(/email/i), "a@example.com");
    await user.type(
      screen.getByLabelText(/password/i),
      "correct-horse-battery",
    );
    await user.click(screen.getByRole("button", { name: /sign in/i }));
    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/dashboard"));
  });

  it("drops an earlier user's cached data before opening the next page", async () => {
    login.mockResolvedValue({ ok: true, data: {} });
    nextParam = "/customers";
    const client = cachedClient();
    let cachedWhenLeaving: number | null = null;
    push.mockImplementation(() => {
      cachedWhenLeaving = client.getQueryCache().getAll().length;
    });
    renderForm(client);

    await signIn(userEvent.setup());

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/customers"));
    expect(cachedWhenLeaving).toBe(0);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(client.getQueryCache().getAll()).toHaveLength(0);
  });

  it("also drops it when a session already exists (409)", async () => {
    login.mockResolvedValue({ ok: false, status: 409, error: {} });
    const client = renderForm();

    await signIn(userEvent.setup());

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/dashboard"));
    expect(client.getQueryCache().getAll()).toHaveLength(0);
  });

  it("keeps the cache when sign-in fails", async () => {
    login.mockResolvedValue({
      ok: false,
      status: 400,
      error: { errors: [{ message: "Wrong password", param: "password" }] },
    });
    const client = renderForm();

    await signIn(userEvent.setup());

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Wrong password",
    );
    expect(client.getQueryCache().getAll()).toHaveLength(1);
    expect(push).not.toHaveBeenCalled();
  });

  it("shows allauth field errors and pending verification", async () => {
    login.mockResolvedValueOnce({
      ok: false,
      status: 400,
      error: { errors: [{ message: "Wrong password", param: "password" }] },
    });
    const user = userEvent.setup();
    renderForm();
    await user.type(screen.getByLabelText(/email/i), "a@example.com");
    await user.type(
      screen.getByLabelText(/password/i),
      "correct-horse-battery",
    );
    await user.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Wrong password",
    );

    login.mockResolvedValueOnce({
      ok: false,
      status: 401,
      error: { data: { flows: [{ id: "verify_email", is_pending: true }] } },
    });
    await user.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      /verify your email/i,
    );
    expect(push).not.toHaveBeenCalled();
  });
});
