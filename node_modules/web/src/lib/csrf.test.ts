import { describe, expect, it } from "vitest";
import { CSRF_COOKIE, readCookie } from "./csrf";

describe("readCookie", () => {
  it("finds a cookie among several", () => {
    expect(readCookie(CSRF_COOKIE, "a=1; ig_csrf=tok%3D1; b=2")).toBe("tok=1");
  });

  it("returns null when absent", () => {
    expect(readCookie(CSRF_COOKIE, "a=1; b=2")).toBeNull();
    expect(readCookie(CSRF_COOKIE, "")).toBeNull();
  });

  it("does not match a cookie whose name merely contains the target", () => {
    expect(readCookie("session", "ig_session=abc")).toBeNull();
  });
});
