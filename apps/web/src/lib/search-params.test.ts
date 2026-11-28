import { afterEach, describe, expect, it, vi } from "vitest";
import { replaceSearchParams } from "./search-params";

describe("replaceSearchParams", () => {
  afterEach(() => {
    window.history.replaceState(null, "", "/");
    vi.restoreAllMocks();
  });

  it("sets and removes values, keeping the rest of the address", () => {
    window.history.replaceState(null, "", "/models/m9?tab=comparison&x=1#top");

    replaceSearchParams({ campaign: "c1", tab: null });

    expect(window.location.pathname).toBe("/models/m9");
    expect(new URLSearchParams(window.location.search).get("campaign")).toBe(
      "c1",
    );
    expect(new URLSearchParams(window.location.search).has("tab")).toBe(false);
    expect(new URLSearchParams(window.location.search).get("x")).toBe("1");
    expect(window.location.hash).toBe("#top");
  });

  it("replaces the entry, and leaves an address that already reads so alone", () => {
    window.history.replaceState(null, "", "/models/m9?tab=comparison");
    const replace = vi.spyOn(window.history, "replaceState");
    const length = window.history.length;

    replaceSearchParams({ tab: "comparison", campaign: "" });

    expect(replace).not.toHaveBeenCalled();
    replaceSearchParams({ campaign: "c2" });
    expect(replace).toHaveBeenCalledTimes(1);
    expect(window.history.length).toBe(length);
  });
});
