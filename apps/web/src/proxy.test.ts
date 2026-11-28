// @vitest-environment node
import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";
import proxy from "./proxy";

const ORIGIN = "http://localhost:3000";

function request(path: string, headers: Record<string, string> = {}) {
  return new NextRequest(new URL(path, ORIGIN), { headers });
}

/**
 * The value the app will read from x-ig-path. NextResponse.next() carries
 * request-header overrides as `x-middleware-request-*` response headers, which
 * Next applies to the request before rendering.
 */
function forwardedPath(response: Response) {
  expect(response.headers.get("x-middleware-next")).toBe("1");
  const overridden =
    response.headers.get("x-middleware-override-headers") ?? "";
  expect(overridden.split(",")).toContain("x-ig-path");
  return response.headers.get("x-middleware-request-x-ig-path");
}

describe("proxy", () => {
  it("forwards the requested path and query with a session cookie", () => {
    const response = proxy(
      request("/settings/members?tab=pending", { cookie: "ig_session=stale" }),
    );
    expect(forwardedPath(response)).toBe("/settings/members?tab=pending");
  });

  it("accepts the secure cookie name too", () => {
    const response = proxy(
      request("/dashboard", { cookie: "__Host-ig_session=abc" }),
    );
    expect(forwardedPath(response)).toBe("/dashboard");
  });

  it("replaces a path header sent by the client", () => {
    const response = proxy(
      request("/products", {
        cookie: "ig_session=abc",
        "x-ig-path": "//evil.example",
      }),
    );
    expect(forwardedPath(response)).toBe("/products");
  });

  it("keeps the other request headers", () => {
    const response = proxy(
      request("/products", {
        cookie: "ig_session=abc",
        "accept-language": "de",
      }),
    );
    expect(response.headers.get("x-middleware-request-cookie")).toBe(
      "ig_session=abc",
    );
    expect(response.headers.get("x-middleware-request-accept-language")).toBe(
      "de",
    );
  });

  it.each([
    "/login?next=%2Fproducts",
    "/signup",
    "/account/password/reset",
  ])("lets public page %s through without a cookie, forwarding its path", (path) => {
    expect(forwardedPath(proxy(request(path)))).toBe(path);
  });

  it("redirects to sign-in with the path and query when there is no cookie", () => {
    const response = proxy(request("/communications?status=stop&page=2"));
    expect(response.status).toBe(307);
    const location = new URL(response.headers.get("location") ?? "");
    expect(location.origin).toBe(ORIGIN);
    expect(location.pathname).toBe("/login");
    expect([...location.searchParams]).toEqual([
      ["next", "/communications?status=stop&page=2"],
    ]);
  });

  it("redirects a plain path exactly as before", () => {
    const response = proxy(request("/settings/members"));
    expect(response.headers.get("location")).toBe(
      `${ORIGIN}/login?next=%2Fsettings%2Fmembers`,
    );
  });

  it("does not treat a look-alike prefix as public", () => {
    const response = proxy(request("/loginx"));
    expect(response.headers.get("location")).toBe(
      `${ORIGIN}/login?next=%2Floginx`,
    );
  });
});
