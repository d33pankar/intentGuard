import { describe, expect, it } from "vitest";
import {
  currentInWindow,
  isNoChange,
  type RecomputeSubject,
  recomputeOffered,
  recomputeRefusal,
  verdictHolds,
} from "./recompute";

function subject(
  id: string,
  fields: Partial<RecomputeSubject> = {},
): RecomputeSubject {
  return {
    id,
    window_id: "2026-10",
    source: "engine",
    status: "DECIDED",
    supersedes_id: null,
    created_at: "2026-10-21T10:00:00Z",
    inputs: [],
    ...fields,
  };
}

describe("recompute's offer", () => {
  it("says a verdict holds a human version and a review of evidence that contests one", () => {
    expect(verdictHolds(subject("d1"))).toBe(false);
    expect(verdictHolds(subject("d1", { source: "review" }))).toBe(true);
    expect(verdictHolds(subject("d1", { source: "override" }))).toBe(true);
    const contested = subject("d1", {
      status: "REQUIRES_REVIEW",
      inputs: [{ review_reason: "" }, { review_reason: "verdict_contested" }],
    });
    expect(verdictHolds(contested)).toBe(true);
    // A plain review the engine sent: no verdict holds it.
    expect(
      verdictHolds(
        subject("d1", {
          status: "REQUIRES_REVIEW",
          inputs: [{ review_reason: "" }],
        }),
      ),
    ).toBe(false);
  });

  it("finds a window's current version whatever the list's order, each window apart", () => {
    const v1 = subject("v1");
    const v2 = subject("v2", {
      supersedes_id: "v1",
      created_at: "2026-10-22T10:00:00Z",
    });
    const other = subject("n1", {
      window_id: "2026-11",
      created_at: "2026-11-02T10:00:00Z",
    });
    for (const listed of [
      [v2, v1, other],
      [v1, other, v2],
    ]) {
      expect(currentInWindow(v2, listed)).toBe(true);
      expect(currentInWindow(v1, listed)).toBe(false);
      // An older window's current version may still be recomputed.
      expect(currentInWindow(other, listed)).toBe(true);
    }
    // A version that supersedes it, written in the same instant, still replaces it.
    expect(
      currentInWindow(v1, [
        v1,
        subject("v2", { supersedes_id: "v1", created_at: v1.created_at }),
      ]),
    ).toBe(false);
  });

  it("offers it on the current version only, and never while a verdict holds it", () => {
    const human = subject("h2", {
      source: "review",
      supersedes_id: "e1",
      created_at: "2026-10-22T10:00:00Z",
    });
    const engine = subject("e1");
    expect(recomputeOffered(human, [human, engine])).toBe(false);
    expect(recomputeOffered(engine, [human, engine])).toBe(false);
    expect(recomputeOffered(engine, [engine])).toBe(true);
  });

  it("never offers a per-communication version of a windowed campaign, nor one whose series waits", () => {
    const legacy = subject("d0", { window_id: "default" });
    const rolling = subject("r1", { window_id: "rolling_30d" });
    const windowed = { windowedCampaign: true, waitingWindows: [] };
    expect(recomputeOffered(legacy, [legacy], windowed)).toBe(false);
    expect(
      recomputeOffered(legacy, [legacy], {
        windowedCampaign: false,
        waitingWindows: [],
      }),
    ).toBe(true);
    expect(recomputeOffered(rolling, [rolling], windowed)).toBe(true);
    expect(
      recomputeOffered(rolling, [rolling], {
        windowedCampaign: true,
        waitingWindows: ["rolling_30d"],
      }),
    ).toBe(false);
  });

  it("words every refusal, and keeps the API's message for one it does not name", () => {
    const refused = (code: string) => ({
      success: false,
      error: { code, title: "Conflict", detail: `api says ${code}` },
    });
    expect(recomputeRefusal(refused("no_change"))).toMatch(/^Nothing changed/);
    expect(recomputeRefusal(refused("decision_superseded"))).toMatch(
      /no longer its window's current version/,
    );
    expect(recomputeRefusal(refused("human_verdict_current"))).toMatch(
      /only new evidence or another verdict replaces it/,
    );
    expect(recomputeRefusal(refused("model_inactive"))).toMatch(
      /no longer active/,
    );
    expect(recomputeRefusal(refused("legacy_decision"))).toMatch(
      /before the campaign decided by windows/,
    );
    expect(recomputeRefusal(refused("window_waiting"))).toMatch(
      /decides at its cutoff, or when the next channel arrives/,
    );
    expect(isNoChange(refused("no_change"))).toBe(true);
    expect(isNoChange(refused("window_waiting"))).toBe(false);
    expect(recomputeRefusal(refused("rate_limited"))).toBe(
      "api says rate_limited",
    );
  });
});
