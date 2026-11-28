import type * as ApiClient from "@intentguard/api-client";
import type { MeOut } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  type MockInstance,
  vi,
} from "vitest";
import { CSRF_COOKIE, CSRF_HEADER } from "@/lib/csrf";
import type * as Form from "./accept-invitation-form";

const push = vi.fn();
const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh }) }));

/** Shaped like a real token (URL-safe), so a URL would carry it verbatim. */
const TOKEN = "Zq3vT8xLk2-Nw_R5sYb7Hc"; // gitleaks:allow (made up)
const PASSWORD = "correct-horse-battery";
/** The CSRF token GET /api/v1/csrf hands out, in its body and its cookie. */
const PRIMED = "csrf-primed-by-get-csrf";
/** The token Django switches to when accepting signs the browser in. */
const ROTATED = "csrf-rotated-at-sign-in";
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

/** What accepting answers: the invited user, signed in. */
const SIGNED_IN: MeOut = {
  user: {
    id: "u-1",
    email: "new@example.com",
    display_name: "Ravi",
    is_staff: false,
  },
  memberships: [],
  active_membership_id: null,
};

type Sent = { method: string; url: string; csrf: string | null; body: string };

/** The browser's CSRF cookie as document.cookie shows it; null when unset. */
let csrfCookie: string | null = null;

/**
 * The requests the shared browser client really sends, recorded by a fetch
 * that answers each one as the API does. A write is refused with 403 unless
 * its X-CSRFToken is the CSRF cookie the browser sends with it, as Django's
 * CsrfViewMiddleware refuses it. GET /api/v1/csrf answers with the token (and
 * its cookie); anything else is a successful accept, which signs the browser
 * in and so rotates the CSRF cookie. Each cookie is the one the response's
 * Set-Cookie leaves in the browser.
 */
const sent: Sent[] = [];
const recordingFetch: typeof fetch = async (input, init) => {
  const request = new Request(input, init);
  const csrf = request.headers.get(CSRF_HEADER);
  sent.push({
    method: request.method,
    url: request.url,
    csrf,
    body: await request.text(),
  });
  if (
    !SAFE_METHODS.has(request.method) &&
    (csrfCookie === null || csrf !== csrfCookie)
  ) {
    return Response.json(
      {
        success: false,
        data: null,
        error: {
          code: "http_error",
          title: "CSRF check Failed",
          detail: null,
          fields: [],
        },
        meta: { request_id: "req-1" },
      },
      { status: 403 },
    );
  }
  const { pathname } = new URL(request.url);
  if (pathname === "/api/v1/csrf") {
    csrfCookie = PRIMED;
    return Response.json({ success: true, data: { csrf_token: PRIMED } });
  }
  if (pathname === "/api/v1/invitations/accept") {
    csrfCookie = ROTATED;
  }
  return Response.json({ success: true, data: SIGNED_IN });
};

/**
 * The page's modules, loaded afresh for every test as a page load loads
 * them: the shared browser client and its CSRF token cache start empty.
 */
let api: typeof ApiClient;
let AcceptInvitationForm: typeof Form.AcceptInvitationForm;

function renderForm(queryClient: QueryClient) {
  render(
    <QueryClientProvider client={queryClient}>
      <AcceptInvitationForm token={TOKEN} email="new@example.com" />
    </QueryClientProvider>,
  );
}

async function acceptAsRavi() {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText(/display name/i), "Ravi");
  await user.type(screen.getByLabelText(/^password/i), PASSWORD);
  await user.type(screen.getByLabelText(/confirm password/i), PASSWORD);
  await user.click(screen.getByRole("button", { name: /accept invitation/i }));
}

/** The requests other than GETs: the writes, in the order they were sent. */
function writes(): Sent[] {
  return sent.filter((request) => request.method !== "GET");
}

describe("AcceptInvitationForm", () => {
  let cookies: MockInstance<() => string>;

  beforeEach(async () => {
    vi.resetModules();
    api = await import("@intentguard/api-client");
    const { configureBrowserClient } = await import("@/lib/api/client");
    ({ AcceptInvitationForm } = await import("./accept-invitation-form"));
    push.mockReset();
    refresh.mockReset();
    sent.length = 0;
    cookies = vi
      .spyOn(document, "cookie", "get")
      .mockImplementation(() =>
        csrfCookie === null ? "" : `${CSRF_COOKIE}=${csrfCookie}`,
      );
    // As AppProviders does for every page: the CSRF header on every write.
    configureBrowserClient();
    api.client.setConfig({
      baseUrl: "http://localhost:3000",
      fetch: recordingFetch,
    });
  });

  afterEach(() => {
    cookies.mockRestore();
    csrfCookie = null;
  });

  it("sends the token in the request body, never in the URL", async () => {
    renderForm(
      new QueryClient({ defaultOptions: { mutations: { retry: 0 } } }),
    );

    await acceptAsRavi();

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/dashboard"));
    expect(writes()).toHaveLength(1);
    const [request] = writes();
    const url = new URL(request.url);
    expect(request.method).toBe("POST");
    expect(url.pathname).toBe("/api/v1/invitations/accept");
    expect(url.search).toBe("");
    // The token is a credential, and a credential never travels in a URL.
    expect(sent.filter((each) => each.url.includes(TOKEN))).toEqual([]);
    expect(JSON.parse(request.body)).toEqual({
      token: TOKEN,
      password: PASSWORD,
      display_name: "Ravi",
    });
  });

  it("primes the CSRF token before accepting, since accepting signs the browser in", async () => {
    renderForm(
      new QueryClient({ defaultOptions: { mutations: { retry: 0 } } }),
    );

    await acceptAsRavi();

    // The page set no CSRF cookie, so the accept leaves only once
    // GET /api/v1/csrf has answered, carrying the token it primed.
    await vi.waitFor(() => expect(writes()).toHaveLength(1));
    expect(
      sent.map((request) => [request.method, new URL(request.url).pathname]),
    ).toEqual([
      ["GET", "/api/v1/csrf"],
      ["POST", "/api/v1/invitations/accept"],
    ]);
    const [accepted] = writes();
    expect(accepted.csrf).toBe(PRIMED);
    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/dashboard"));
  });

  it("sends the CSRF token that signing in rotated with the next write", async () => {
    renderForm(
      new QueryClient({ defaultOptions: { mutations: { retry: 0 } } }),
    );
    await acceptAsRavi();
    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/dashboard"));

    // Whatever the user does next, switching organization for one.
    const { response } = await api.meSetActiveOrg({ body: { org_id: "o-1" } });

    expect(response?.status).toBe(200);
    expect(
      writes().map((request) => [new URL(request.url).pathname, request.csrf]),
    ).toEqual([
      ["/api/v1/invitations/accept", PRIMED],
      ["/api/v1/me/active-org", ROTATED],
    ]);
  });

  it("clears the cache before opening the organization it signed in to", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { mutations: { retry: 0 } },
    });
    // Whatever an earlier user of this tab looked at.
    queryClient.setQueryData([{ _id: "membersList" }], { data: [] });
    let cachedWhenLeaving: number | null = null;
    push.mockImplementation(() => {
      cachedWhenLeaving = queryClient.getQueryCache().getAll().length;
    });
    renderForm(queryClient);

    await acceptAsRavi();

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/dashboard"));
    expect(cachedWhenLeaving).toBe(0);
    expect(refresh).toHaveBeenCalledTimes(1);
  });
});
