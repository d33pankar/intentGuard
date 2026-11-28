import { describe, expect, it } from "vitest";
import { dayAfter, dayStart, periodLabel } from "./periods";

describe("dayStart and dayAfter", () => {
  it("read a day as midnight UTC, and its end as the next midnight, with an offset", () => {
    expect(dayStart("2026-11-21")).toBe("2026-11-21T00:00:00.000Z");
    expect(dayAfter("2026-11-21")).toBe("2026-11-22T00:00:00.000Z");
    expect(dayAfter("2026-12-31")).toBe("2027-01-01T00:00:00.000Z");
  });

  it.each([
    "",
    "21/11/2026",
    "2026-13-01",
    "soon",
  ])("have no instant for %j", (day) => {
    expect(dayStart(day)).toBeNull();
    expect(dayAfter(day)).toBeNull();
  });
});

describe("periodLabel", () => {
  it("says whole days with the last one included", () => {
    expect(
      periodLabel("2026-11-01T00:00:00.000Z", "2026-11-22T00:00:00.000Z"),
    ).toBe("2026-11-01 to 2026-11-21 (UTC)");
    expect(
      periodLabel("2026-11-21T00:00:00+00:00", "2026-11-22T00:00:00+00:00"),
    ).toBe("2026-11-21 (UTC)");
    expect(periodLabel("2026-11-01T00:00:00Z", null)).toBe(
      "From 2026-11-01 (UTC)",
    );
    expect(periodLabel(null, "2026-11-22T00:00:00Z")).toBe(
      "Up to 2026-11-21 (UTC)",
    );
    expect(periodLabel(null, null)).toBe("Any time");
  });

  it("says other instants as times, the end left out", () => {
    expect(periodLabel("2026-11-01T09:30:00Z", null)).toMatch(/^From /);
    expect(periodLabel(null, "2026-11-01T09:30:00Z")).toMatch(/^Before /);
    expect(periodLabel("2026-11-01T00:00:00Z", "2026-11-01T09:30:00Z")).toMatch(
      / to before /,
    );
  });
});
