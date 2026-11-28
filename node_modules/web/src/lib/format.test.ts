import type { CampaignOut } from "@intentguard/api-client";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  campaignLabel,
  formatCommunicationTime,
  formatDate,
  formatDuration,
  labelOf,
  percentOf,
  titleCase,
} from "./format";

describe("formatDate", () => {
  it("renders a dash for missing or invalid dates", () => {
    expect(formatDate(null)).toBe("—");
    expect(formatDate("not a date")).toBe("—");
  });

  it("renders a locale string for valid dates", () => {
    expect(formatDate("2026-10-29T10:00:00Z")).not.toBe("—");
  });
});

describe("formatCommunicationTime", () => {
  // "Date of Call: 2026-10-17" is stored as midnight UTC of that day.
  const MIDNIGHT_UTC = "2026-10-17T00:00:00Z";
  const dateOnly = { event_time: MIDNIGHT_UTC, event_date_only: true };
  // 17 October 2026 as the default locale writes a calendar date.
  const october17 = () => new Date(2026, 9, 17).toLocaleDateString();

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("formats a full event time like formatDate", () => {
    const value = "2026-10-17T09:45:00Z";
    expect(
      formatCommunicationTime({ event_time: value, event_date_only: false }),
    ).toBe(formatDate(value));
  });

  it("keeps a date-only value on its day in a negative-offset timezone", () => {
    vi.stubEnv("TZ", "America/New_York");
    // The premise: read in local time, this instant is the evening before.
    expect(new Date(MIDNIGHT_UTC).getDate()).toBe(16);
    const shown = formatCommunicationTime(dateOnly);
    expect(shown).toBe(october17());
    expect(shown).not.toBe(new Date(MIDNIGHT_UTC).toLocaleDateString());
  });

  it("shows a date-only value without inventing a time east of UTC", () => {
    vi.stubEnv("TZ", "Asia/Kolkata");
    // The premise: formatDate would show this instant as 05:30 in India.
    expect(new Date(MIDNIGHT_UTC).getHours()).toBe(5);
    expect(formatCommunicationTime(dateOnly)).toBe(october17());
  });

  it("renders a dash for an invalid time in either mode", () => {
    for (const event_date_only of [true, false]) {
      expect(
        formatCommunicationTime({ event_time: "not a date", event_date_only }),
      ).toBe("—");
      expect(formatCommunicationTime({ event_time: "", event_date_only })).toBe(
        "—",
      );
    }
  });
});

describe("campaignLabel", () => {
  it("names the product before the campaign", () => {
    expect(campaignLabel({ name: "Q4 push", product_name: "Gold Card" })).toBe(
      "Gold Card · Q4 push",
    );
  });

  it("tells apart the default campaigns every product starts with", () => {
    const labels = ["Gold Card", "Platinum Card"].map((product_name) =>
      campaignLabel({ name: "Default", product_name }),
    );
    expect(labels).toEqual(["Gold Card · Default", "Platinum Card · Default"]);
  });

  it("takes a whole campaign from the API", () => {
    const campaign: CampaignOut = {
      id: "c1",
      product_id: "p1",
      product_name: "Gold Card",
      name: "Default",
      status: "active",
      window_policy: "per_communication",
      is_default: true,
      created_at: "2026-10-30T10:00:00Z",
      model_version: null,
    };
    expect(campaignLabel(campaign)).toBe("Gold Card · Default");
  });
});

describe("titleCase", () => {
  it("turns snake_case into words", () => {
    expect(titleCase("per_communication")).toBe("Per Communication");
    expect(titleCase("monthly")).toBe("Monthly");
  });
});

describe("formatDuration", () => {
  const MINUTE = 60_000;
  const HOUR = 60 * MINUTE;

  it.each([
    [0, "1 min"],
    [59 * 1000, "1 min"],
    [42 * MINUTE + 30_000, "42 min"],
    [HOUR, "1 h"],
    [47 * HOUR + 59 * MINUTE, "47 h"],
    [48 * HOUR, "2 d"],
    [10 * 24 * HOUR + 5 * HOUR, "10 d"],
  ])("reads %i ms as %s", (ms, text) => {
    expect(formatDuration(ms)).toBe(text);
  });

  it("ignores the sign: the caller says whether the span is behind or ahead", () => {
    expect(formatDuration(-3 * HOUR)).toBe("3 h");
  });
});

describe("labelOf", () => {
  const LABELS = { open: "Open", on_hold: "Waiting" };

  it("reads the table, and renders what it does not name", () => {
    expect(labelOf(LABELS, "on_hold")).toBe("Waiting");
    expect(labelOf(LABELS, "brand_new")).toBe("Brand New");
    expect(labelOf(LABELS, "RAW", (value) => value)).toBe("RAW");
  });

  it("never names a value by an inherited property", () => {
    expect(labelOf(LABELS, "constructor")).toBe("Constructor");
    expect(labelOf(LABELS, "toString")).toBe("ToString");
  });
});

describe("percentOf", () => {
  it.each([
    [0, 4, 0],
    [1, 4, 25],
    [4, 4, 100],
    // Rounded down: 100 only once all of it is counted.
    [9_999, 10_000, 99],
    [0, 0, 0],
    [5, 4, 100],
  ])("%i of %i is %i%%", (part, total, percent) => {
    expect(percentOf(part, total)).toBe(percent);
  });
});
