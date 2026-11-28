import { beforeEach, describe, expect, it, vi } from "vitest";

const deleteSession = vi.fn();
vi.mock("@intentguard/api-client", () => ({
  auth: { deleteApiAuthBrowserV1AuthSession: () => deleteSession() },
}));

import { logout } from "./api";

describe("logout", () => {
  beforeEach(() => {
    deleteSession.mockReset();
  });

  it("succeeds once allauth reports no session (401)", async () => {
    deleteSession.mockResolvedValue({
      error: { status: 401, meta: { is_authenticated: false } },
      response: new Response(null, { status: 401 }),
    });
    await expect(logout()).resolves.toBe(true);
  });

  it("fails when the session may still exist", async () => {
    // The generated client returns network failures instead of throwing.
    deleteSession.mockResolvedValueOnce({
      error: new TypeError("Failed to fetch"),
      response: undefined,
    });
    await expect(logout()).resolves.toBe(false);
    deleteSession.mockResolvedValueOnce({
      error: { detail: "CSRF Failed" },
      response: new Response(null, { status: 403 }),
    });
    await expect(logout()).resolves.toBe(false);
    deleteSession.mockResolvedValueOnce({
      error: "Server Error",
      response: new Response(null, { status: 500 }),
    });
    await expect(logout()).resolves.toBe(false);
  });
});
