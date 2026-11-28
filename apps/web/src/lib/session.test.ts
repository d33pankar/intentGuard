// @vitest-environment node
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  meGet: vi.fn(),
  headers: vi.fn(),
  // Like the real redirect(), interrupts the caller by throwing.
  redirect: vi.fn((url: string): never => {
    throw new Error(`NEXT_REDIRECT ${url}`);
  }),
}));

vi.mock("server-only", () => ({}));
vi.mock("@intentguard/api-client", () => ({ meGet: mocks.meGet }));
vi.mock("@/lib/api/server", () => ({ apiClient: async () => ({}) }));
vi.mock("next/server", () => ({ connection: async () => undefined }));
vi.mock("next/headers", () => ({ headers: mocks.headers }));
vi.mock("next/navigation", () => ({ redirect: mocks.redirect }));

import { requireSession } from "./session";

const me = {
  user: { id: "u-1", email: "a@example.com" },
  memberships: [],
  active_membership_id: null,
};

function signedOut() {
  mocks.meGet.mockResolvedValue({
    data: undefined,
    response: { ok: false, status: 401 },
  });
}

function requested(path: string | null) {
  const headers = new Headers();
  if (path !== null) {
    headers.set("x-ig-path", path);
  }
  mocks.headers.mockResolvedValue(headers);
}

describe("requireSession", () => {
  beforeEach(() => {
    mocks.meGet.mockReset();
    mocks.headers.mockReset();
    mocks.redirect.mockClear();
  });

  it("returns the user without reading the request for a valid session", async () => {
    mocks.meGet.mockResolvedValue({
      data: { data: me },
      response: { ok: true, status: 200 },
    });
    await expect(requireSession()).resolves.toBe(me);
    expect(mocks.headers).not.toHaveBeenCalled();
    expect(mocks.redirect).not.toHaveBeenCalled();
  });

  it("returns to the requested path and query after sign-in", async () => {
    signedOut();
    requested("/settings/members?tab=pending&page=2");
    await expect(requireSession()).rejects.toThrow("NEXT_REDIRECT");
    expect(mocks.redirect).toHaveBeenCalledWith(
      "/login?next=%2Fsettings%2Fmembers%3Ftab%3Dpending%26page%3D2",
    );
  });

  it("prefers an explicit next over the requested path", async () => {
    signedOut();
    requested("/settings/members");
    await expect(requireSession("/orgs/new")).rejects.toThrow("NEXT_REDIRECT");
    expect(mocks.redirect).toHaveBeenCalledWith("/login?next=%2Forgs%2Fnew");
  });

  it("falls back to the dashboard when the path was not forwarded", async () => {
    signedOut();
    requested(null);
    await expect(requireSession()).rejects.toThrow("NEXT_REDIRECT");
    expect(mocks.redirect).toHaveBeenCalledWith("/login?next=%2Fdashboard");
  });

  it("treats a network failure as signed out", async () => {
    mocks.meGet.mockRejectedValue(new TypeError("fetch failed"));
    requested("/products");
    await expect(requireSession()).rejects.toThrow("NEXT_REDIRECT");
    expect(mocks.redirect).toHaveBeenCalledWith("/login?next=%2Fproducts");
  });

  it.each([
    "//evil.example",
    "/\\evil.example",
    "https://evil.example",
    "/\t/evil.example",
  ])("never sends next off-site (header %j)", async (hostile) => {
    signedOut();
    requested(hostile);
    await expect(requireSession()).rejects.toThrow("NEXT_REDIRECT");
    expect(mocks.redirect).toHaveBeenCalledWith("/login?next=%2Fdashboard");
  });

  it("never sends an unsafe explicit next off-site", async () => {
    signedOut();
    requested("/settings/members");
    await expect(requireSession("//evil.example")).rejects.toThrow(
      "NEXT_REDIRECT",
    );
    expect(mocks.redirect).toHaveBeenCalledWith("/login?next=%2Fdashboard");
  });
});
