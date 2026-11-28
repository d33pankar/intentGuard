import { describe, expect, it } from "vitest";
import { DEFAULT_NEXT, safeNext } from "./safe-next";

describe("safeNext", () => {
  it.each([
    "/dashboard",
    "/settings/members",
    "/communications?status=stop&page=2",
    "/customers/c-42#history",
    "/",
    // Still paths on this origin: encoded slashes are not decoded, and a URL
    // after the first segment is just text.
    "/products/%2F%2Fevil.example",
    "/https://evil.example",
    "/@evil.example",
  ])("keeps the same-origin path %j", (path) => {
    expect(safeNext(path)).toBe(path);
  });

  it.each<[string, string | null | undefined]>([
    ["a missing value", null],
    ["an undefined value", undefined],
    ["an empty string", ""],
    ["a path without a leading slash", "dashboard"],
    ["a protocol-relative URL", "//evil.example"],
    ["a protocol-relative URL with a path", "//evil.example/settings"],
    ["three slashes", "///evil.example"],
    ["a backslash after the slash", "/\\evil.example"],
    ["a backslash then a slash", "/\\/evil.example"],
    ["leading backslashes", "\\\\evil.example"],
    ["an absolute URL", "https://evil.example/dashboard"],
    ["a javascript: URL", "javascript:alert(1)"],
    ["a data: URL", "data:text/html,<script>alert(1)</script>"],
    ["a tab the URL parser drops", "/\t/evil.example"],
    ["a newline the URL parser drops", "/\n/evil.example"],
    ["a carriage return", "/\r/evil.example"],
    ["a NUL byte", "/dashboard\u0000"],
    ["DEL", "/dash\u007fboard"],
    ["a C1 control", "/dash\u0085board"],
    ["a leading space", " /dashboard"],
  ])("rejects %s", (_label, value) => {
    expect(safeNext(value)).toBe(DEFAULT_NEXT);
  });

  it("falls back to the dashboard by default", () => {
    expect(DEFAULT_NEXT).toBe("/dashboard");
  });

  it("uses the caller's fallback", () => {
    expect(safeNext("//evil.example", "/orgs/new")).toBe("/orgs/new");
    expect(safeNext(null, "/orgs/new")).toBe("/orgs/new");
  });
});
