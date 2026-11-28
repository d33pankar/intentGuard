// @vitest-environment node
import type { InvitationPublicOut } from "@intentguard/api-client";
import { afterEach, describe, expect, it, vi } from "vitest";

const visitor = vi.hoisted(() => ({
  // The visitor's cookies, which the server-side client forwards to the API.
  cookies: "ig_csrf=csrf-1; ig_session=session-1",
}));

vi.mock("server-only", () => ({}));
vi.mock("next/headers", () => ({
  cookies: async () => ({ toString: () => visitor.cookies }),
}));

import { lookupInvitation } from "./invitations";

/** Shaped like a real token (URL-safe), so a URL would carry it verbatim. */
const TOKEN = "Zq3vT8xLk2-Nw_R5sYb7Hc"; // gitleaks:allow (made up)
const INVITATION: InvitationPublicOut = {
  email: "invitee@example.com",
  org_name: "Lab",
  role: "analyst",
  expires_at: "2026-11-07T10:00:00Z",
};

type Sent = { method: string; url: string; headers: Headers; body: string };

/** The API's error envelope, as its exception handlers render it. */
function problem(status: number, code: string, title: string) {
  return Response.json(
    {
      success: false,
      data: null,
      error: { code, title, detail: null, fields: [] },
      meta: { request_id: "req-1" },
    },
    { status },
  );
}

/**
 * Answers every request the server-side client sends with `answer()`,
 * recording what was sent: the real client and SDK build the request.
 */
function apiAnswers(answer: () => Response): Sent[] {
  const sent: Sent[] = [];
  const api: typeof fetch = async (input, init) => {
    const request = new Request(input, init);
    sent.push({
      method: request.method,
      url: request.url,
      headers: request.headers,
      body: await request.text(),
    });
    return answer();
  };
  vi.stubGlobal("fetch", api);
  return sent;
}

describe("lookupInvitation", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("posts the token in the body from the server, never in the URL", async () => {
    const sent = apiAnswers(() =>
      Response.json({ success: true, data: INVITATION }),
    );

    await expect(lookupInvitation(TOKEN)).resolves.toEqual({
      status: "found",
      invitation: INVITATION,
    });

    expect(sent).toHaveLength(1);
    const [request] = sent;
    const url = new URL(request.url);
    expect(request.method).toBe("POST");
    expect(url.pathname).toBe("/api/v1/invitations/lookup");
    expect(url.search).toBe("");
    // The token is a credential, and a credential never travels in a URL.
    expect(request.url).not.toContain(TOKEN);
    expect(request.headers.get("content-type")).toBe("application/json");
    expect(JSON.parse(request.body)).toEqual({ token: TOKEN });
    // A lookup writes nothing, so the route asks for no CSRF token.
    expect(request.headers.get("x-csrftoken")).toBeNull();
    // The visitor's session travels as it does for every server-side call.
    expect(request.headers.get("cookie")).toBe(visitor.cookies);
  });

  it.each([
    ["404", "an unknown, expired, revoked or used token", 404, "not_found"],
    ["422", "a malformed token", 422, "validation_error"],
  ])("reports the token refused when the API answers %s (%s)", async (_, __, status, code) => {
    apiAnswers(() => problem(status, code, "Refused"));

    await expect(lookupInvitation(TOKEN)).resolves.toEqual({
      status: "refused",
    });
  });

  it.each([
    ["a 500", () => problem(500, "internal_error", "Internal server error")],
    [
      "a 503 from the proxy",
      () =>
        new Response("Service Unavailable", {
          status: 503,
          headers: { "content-type": "text/plain" },
        }),
    ],
    ["a 429", () => problem(429, "http_error", "Too many requests")],
    [
      "a 200 without the invitation",
      () => Response.json({ success: true, data: null }),
    ],
  ])("reports the API unavailable, not the token refused, for %s", async (_, answer) => {
    const sent = apiAnswers(answer);

    await expect(lookupInvitation(TOKEN)).resolves.toEqual({
      status: "unavailable",
    });
    expect(sent).toHaveLength(1);
  });

  it("reports the API unavailable when the request gets no answer at all", async () => {
    const sent = apiAnswers(() => {
      // What Node's fetch throws when the API refuses the connection.
      throw new TypeError("fetch failed");
    });

    await expect(lookupInvitation(TOKEN)).resolves.toEqual({
      status: "unavailable",
    });
    expect(sent).toHaveLength(1);
  });
});
