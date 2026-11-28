import { afterEach, describe, expect, it, vi } from "vitest";
import {
  anyCounted,
  availabilityText,
  CUTOFF_HOURS,
  channelWeight,
  fusedByLearned,
  fusionLabel,
  fusionSummary,
  inputReasonText,
  inputText,
  isWindowed,
  MIN_CHANNELS,
  missingChannelsText,
  readinessSummary,
  sameWindow,
  shareText,
  utcText,
  WINDOW_OPT_OUT,
  windowBoundsText,
  windowPolicyDescription,
  windowPolicyLabel,
  windowPolicyOptOut,
  windowText,
} from "./windows";

const CHANNELS = ["call", "email", "chat", "form"] as const;

describe("windowText", () => {
  it("names a per-communication version's window as such", () => {
    const window = {
      window_id: "default",
      window_start: null,
      window_end: null,
    };
    expect(isWindowed(window)).toBe(false);
    expect(windowText(window)).toBe("Per communication");
  });

  it("names a month by its id, in UTC, whatever the browser's zone", () => {
    expect(
      windowText({
        window_id: "2026-10",
        window_start: "2026-10-01T00:00:00Z",
        window_end: "2026-11-01T00:00:00Z",
      }),
    ).toBe("October 2026");
    expect(
      windowText({
        window_id: "2027-01",
        window_start: "2027-01-01T00:00:00Z",
        window_end: "2027-02-01T00:00:00Z",
      }),
    ).toBe("January 2027");
  });

  const ROLLING = {
    window_id: "rolling_30d",
    window_start: "2026-09-15T22:45:00Z",
    window_end: "2026-10-15T22:45:00Z",
  };

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("names a rolling window by the event it ends on, in UTC", () => {
    expect(windowText(ROLLING)).toBe("30 days to 15 Oct 2026, 22:45 UTC");
  });

  it("keeps a rolling window's end in UTC east of it, where the day differs", () => {
    vi.stubEnv("TZ", "Asia/Kolkata");
    // The premise: read in local time, the end falls on the next day at 04:15.
    const local = new Date(ROLLING.window_end);
    expect([local.getDate(), local.getHours()]).toEqual([16, 4]);
    expect(windowText(ROLLING)).toBe("30 days to 15 Oct 2026, 22:45 UTC");
  });

  it("reads a missing or invalid instant as none", () => {
    expect(utcText(null)).toBeNull();
    expect(utcText("not a date")).toBeNull();
    expect(windowText({ ...ROLLING, window_end: null })).toBe("30 days to —");
  });

  it("reads a window the screens do not know in words", () => {
    expect(
      windowText({
        window_id: "fortnight_a",
        window_start: "2026-10-01T00:00:00Z",
        window_end: "2026-10-15T00:00:00Z",
      }),
    ).toBe("Fortnight A");
  });
});

describe("inputs", () => {
  it("says what each input was to the fused score", () => {
    expect(availabilityText("present")).toBe("counted");
    expect(availabilityText("no_signal")).toBe(
      "not counted: a bare reply, no signal",
    );
    expect(availabilityText("unweighted")).toBe(
      "not counted: its channel weighs 0",
    );
    expect(availabilityText("model_inactive")).toBe(
      "not counted: its model is no longer active",
    );
    expect(availabilityText("opt_out")).toBe("opt-out: it stops the window");
    expect(availabilityText("held_back")).toBe("held back");
  });

  it("shows a counted sliver's share as under 0.01, never 0", () => {
    expect(shareText(0.4)).toBe("0.40");
    expect(shareText(0.004)).toBe("<0.01");
    expect(shareText(0)).toBe("0");
    expect(anyCounted([{ availability: "no_signal" }])).toBe(false);
    expect(
      anyCounted([{ availability: "opt_out" }, { availability: "present" }]),
    ).toBe(true);
  });

  it("puts an input in one line, its channel first", () => {
    expect(
      inputText({
        channel: "form",
        score_used: 0.814,
        score_kind: "calibrated",
        weight_used: 0.25,
        availability: "present",
        review_reason: "",
      }),
    ).toBe("Feedback form · 0.81 calibrated · share 0.25 · counted");
  });

  it("shows no share for an input of a learned fusion, whose score is no weighted sum", () => {
    const line = {
      channel: "call",
      score_used: 0.7,
      score_kind: "raw",
      weight_used: 0.5,
      availability: "present",
      review_reason: "",
    };
    expect(inputText(line, "learned")).toBe("Call · 0.70 raw · counted");
    expect(inputText(line, "weighted")).toBe(
      "Call · 0.70 raw · share 0.50 · counted",
    );
    expect(fusedByLearned("learned")).toBe(true);
    expect(fusedByLearned("average")).toBe(false);
    expect(fusedByLearned(null)).toBe(false);
  });

  it("says an input contests a held verdict when it carries verdict_contested", () => {
    expect(
      inputText({
        channel: "email",
        score_used: 0.2,
        score_kind: "raw",
        weight_used: 0.5,
        availability: "present",
        review_reason: "verdict_contested",
      }),
    ).toBe(
      "Email · 0.20 raw · share 0.50 · counted · new since the reviewer's verdict, and disagrees with it",
    );
    expect(inputReasonText("calibration_missing")).toBeNull();
  });

  it("names the missing channels, or none", () => {
    expect(missingChannelsText([])).toBeNull();
    expect(missingChannelsText(["email", "form"])).toBe("Email, Feedback form");
  });
});

describe("window policies", () => {
  it("says what each policy does", () => {
    expect(windowPolicyLabel("monthly")).toBe("Monthly");
    expect(windowPolicyDescription("monthly")).toMatch(
      /calendar month of the event time, in UTC/,
    );
    expect(windowPolicyDescription("rolling_30d")).toMatch(
      /30 days up to the customer's newest communication, by its event time \(never today's date/,
    );
    expect(windowPolicyDescription("per_communication")).toMatch(
      /decides on its own/,
    );
    expect(windowPolicyOptOut("monthly")).toBe(WINDOW_OPT_OUT);
    expect(windowPolicyOptOut("rolling_30d")).toBe(WINDOW_OPT_OUT);
    expect(windowPolicyOptOut("per_communication")).toBe("");
    expect(WINDOW_OPT_OUT).toMatch(
      /also the month it was received; a later window starts again\. This rule awaits the product owner's decision\./,
    );
    expect(windowPolicyLabel("quarterly")).toBe("Quarterly");
    expect(windowPolicyDescription("quarterly")).toBe("");
  });
});

describe("windows beside each other (slice 4.8)", () => {
  const may = {
    window_id: "rolling_30d",
    window_start: "2026-05-01T00:00:00Z",
    window_end: "2026-05-30T10:00:00Z",
  };

  it("tells a restarted rolling series' window from the one before", () => {
    expect(sameWindow(may, { ...may })).toBe(true);
    expect(
      sameWindow(may, { ...may, window_start: "2026-05-01T00:00:00+00:00" }),
    ).toBe(true);
    expect(
      sameWindow(may, { ...may, window_start: "2026-08-10T00:00:00Z" }),
    ).toBe(false);
    expect(sameWindow(may, { ...may, window_id: "2026-05" })).toBe(false);
  });

  it("states a window's bounds in UTC, and none for a per-communication version", () => {
    expect(windowBoundsText(may)).toBe(
      "1 May 2026, 00:00 UTC to 30 May 2026, 10:00 UTC",
    );
    expect(
      windowBoundsText({
        window_id: "default",
        window_start: null,
        window_end: null,
      }),
    ).toBeNull();
  });
});

describe("fusionSummary", () => {
  const policy = {
    fusion: "average",
    channel_weights: {},
    expected_channels: [],
    within_channel: "latest",
    review_on_conflict: true,
  };

  it("weighs a channel the policy does not name 1", () => {
    expect(channelWeight({ email: 2 }, "email")).toBe(2);
    expect(channelWeight({ email: 2 }, "call")).toBe(1);
    expect(channelWeight({ form: 0 }, "form")).toBe(0);
  });

  it("summarizes an average and a weighted version", () => {
    expect(fusionSummary(policy, CHANNELS)).toBe(
      "Average · newest per channel · conflicts to review",
    );
    expect(
      fusionSummary(
        {
          ...policy,
          fusion: "weighted",
          channel_weights: { call: 2, form: 0.5 },
          expected_channels: ["email"],
          within_channel: "mean",
          review_on_conflict: false,
        },
        CHANNELS,
      ),
    ).toBe(
      "Weighted: call 2, email 1, chat 1, form 0.5 · expects email · newest 20 averaged per channel · conflicts fused",
    );
  });

  it("says how long a version's windows wait, when they wait at all (slice 4.8)", () => {
    expect(readinessSummary({ min_channels: 1, cutoff_hours: 24 })).toBeNull();
    // A version from before readiness decides at its first channel.
    expect(readinessSummary({})).toBeNull();
    expect(readinessSummary({ min_channels: 2, cutoff_hours: 24 })).toBe(
      "waits for 2 channels, at most 24 h",
    );
    expect(
      fusionSummary({ ...policy, min_channels: 3, cutoff_hours: 72 }, CHANNELS),
    ).toBe(
      "Average · newest per channel · conflicts to review · waits for 3 channels, at most 72 h",
    );
    expect(MIN_CHANNELS).toEqual({ min: 1, max: 4, default: 1 });
    expect(CUTOFF_HOURS).toEqual({ min: 1, max: 720, default: 72 });
  });

  it("names a stored learned fusion by how it fuses", () => {
    // A decision fused by learned numbers (slice 4.9).
    expect(fusionLabel("learned")).toBe("Learned");
    // A version stored with learned before 4.9 holds no numbers.
    expect(fusionSummary({ ...policy, fusion: "learned" }, CHANNELS)).toBe(
      "Learned (fuses as average) · newest per channel · conflicts to review",
    );
    expect(
      fusionSummary(
        { ...policy, fusion: "learned", learned: { channels: ["call"] } },
        CHANNELS,
      ),
    ).toBe("Learned · newest per channel · conflicts to review");
  });
});
