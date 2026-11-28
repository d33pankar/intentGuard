import { describe, expect, it } from "vitest";
import { backfill, estimate } from "@/test/backfills";
import { refusal } from "@/test/llm";
import {
  BACKFILL_BATCH_POLL_MS,
  BACKFILL_LIMIT_MAX,
  BACKFILL_POLL_MS,
  backfillErrorText,
  backfillModeLabel,
  backfillModePhrase,
  backfillPollMs,
  backfillRefusal,
  backfillSchema,
  backfillStatusLabel,
  batchOffered,
  capText,
  charactersText,
  estimateFieldRefusal,
  estimateOutdated,
  isCancellable,
  isUnsettled,
  modeAfterEstimate,
  phaseText,
  progressText,
  rangeOf,
  requestBytesText,
  sameRange,
  settledPercent,
  startBlocker,
} from "./backfills";

const valid = {
  campaign_id: "c1",
  from: "2026-10-24",
  to: "2026-11-22",
  limit: "100",
  mode: "jobs",
  prompt_style: "",
};

describe("the backfill form", () => {
  it("takes the API's bounds and sends whole UTC days as [from, to)", () => {
    const parsed = backfillSchema.parse(valid);

    expect(parsed.limit).toBe(100);
    expect(rangeOf(parsed)).toEqual({
      campaign_id: "c1",
      range_from: "2026-10-24T00:00:00.000Z",
      // The last day is included: the range ends at the next midnight.
      range_to: "2026-11-23T00:00:00.000Z",
      limit: 100,
      mode: "jobs",
      prompt_style: "",
    });
  });

  it.each([
    [{ campaign_id: "" }, "Choose a campaign"],
    [{ from: "" }, "Give the first day of the period"],
    [{ to: "2026-13-40" }, "Give the last day of the period"],
    [{ to: "2026-10-01" }, "The period ends before it starts"],
    [{ limit: "0" }, "1 to 10,000 calls"],
    [{ limit: String(BACKFILL_LIMIT_MAX + 1) }, "1 to 10,000 calls"],
    [{ limit: "2.5" }, "The limit is a whole number of calls"],
    [{ limit: "many" }, "The limit is a whole number of calls"],
  ])("refuses %j", (change, message) => {
    const result = backfillSchema.safeParse({ ...valid, ...change });

    expect(result.success).toBe(false);
    expect(result.error?.issues.map((i) => i.message)).toContain(message);
  });

  it("accepts the largest limit, and a one-day period", () => {
    expect(
      backfillSchema.safeParse({
        ...valid,
        limit: String(BACKFILL_LIMIT_MAX),
        to: valid.from,
      }).success,
    ).toBe(true);
  });

  it("holds an estimate to the request it was made for", () => {
    const asked = rangeOf(backfillSchema.parse(valid));

    expect(sameRange(asked, { ...asked })).toBe(true);
    expect(sameRange(asked, { ...asked, limit: 101 })).toBe(false);
    expect(sameRange(asked, { ...asked, mode: "provider_batch" })).toBe(false);
    expect(sameRange(asked, { ...asked, campaign_id: "c2" })).toBe(false);
    expect(sameRange(asked, { ...asked, prompt_style: "literal" })).toBe(false);
    // An omitted mode is the API's default.
    expect(sameRange({ ...asked, mode: undefined }, asked)).toBe(true);
  });
});

describe("the provider's batch interface", () => {
  it("is offered only where the estimate says the model has one and the range fits it", () => {
    expect(batchOffered(estimate({ batch_supported: true }))).toBe(true);
    expect(batchOffered(estimate({ batch_supported: false }))).toBe(false);
    expect(
      batchOffered(estimate({ batch_supported: true, fits_one_batch: false })),
    ).toBe(false);
  });

  it("falls back to jobs when it is not offered, and keeps a mode that is", () => {
    const none = estimate({ batch_supported: true, fits_one_batch: false });
    expect(modeAfterEstimate("provider_batch", none)).toBe("jobs");
    expect(modeAfterEstimate("jobs", none)).toBe("jobs");
    expect(
      modeAfterEstimate("provider_batch", estimate({ batch_supported: true })),
    ).toBe("provider_batch");
  });

  it("names the modes", () => {
    expect(backfillModeLabel("jobs")).toBe("One job per call");
    expect(backfillModeLabel("provider_batch")).toBe(
      "The provider's batch interface",
    );
    expect(backfillModePhrase("provider_batch")).toBe(
      "through the provider's batch interface",
    );
  });
});

describe("what an estimate says", () => {
  it("says the characters as measured, or as sampled", () => {
    expect(charactersText(estimate({ characters: 1200 }))).toBe(
      "1,200 characters",
    );
    expect(
      charactersText(
        estimate({ characters: 90_000, characters_sampled: true }),
      ),
    ).toBe(
      "About 90,000 characters, measured on a sample of the calls and scaled to all of them",
    );
    expect(requestBytesText(2048)).toBe("about 2.0 KiB");
  });

  it("says the cap left, and when it is short", () => {
    expect(capText(estimate())).toBe("197 requests left today (UTC).");
    expect(capText(estimate({ cap_remaining: 2, requests: 3 }))).toBe(
      "2 requests left today (UTC): fewer than this range needs.",
    );
    expect(capText(estimate({ cap_remaining: null, requests: 0 }))).toMatch(
      /No cap: this model scores here/,
    );
  });

  it("names what stands in the way of starting, and nothing when nothing does", () => {
    expect(startBlocker(estimate())).toBeNull();
    expect(startBlocker(estimate({ count: 0, requests: 0 }))).toMatch(
      /Nothing to score in this range.*already has this model's shadow row.*a call not scored yet is not counted/,
    );
    expect(startBlocker(estimate({ consent_granted: false }))).toMatch(
      /No owner's consent stands/,
    );
    expect(startBlocker(estimate({ cap_remaining: 2 }))).toMatch(
      /fewer requests left today/,
    );
    // A local model has no consent and no cap.
    expect(
      startBlocker(
        estimate({ requests: 0, cap_remaining: null, consent_granted: null }),
      ),
    ).toBeNull();
  });
});

describe("a backfill's progress", () => {
  it("is unsettled while it runs, and a cancelled provider batch until the provider ends it", () => {
    expect(isUnsettled(backfill())).toBe(true);
    expect(
      isUnsettled(
        backfill({
          mode: "provider_batch",
          status: "cancelled",
          completed_at: null,
        }),
      ),
    ).toBe(true);
    expect(
      isUnsettled(
        backfill({ status: "completed", completed_at: "2026-11-23T10:05:00Z" }),
      ),
    ).toBe(false);
    expect(
      isUnsettled(
        backfill({
          mode: "provider_batch",
          status: "cancelled",
          completed_at: "2026-11-23T10:05:00Z",
        }),
      ),
    ).toBe(false);
    expect(isCancellable(backfill())).toBe(true);
    expect(isCancellable(backfill({ status: "cancelled" }))).toBe(false);
  });

  it("stops at a terminal status or at `completed_at`, whichever says it is over", () => {
    // A status that ended it, with no time written (never waited for)...
    for (const status of ["completed", "failed"]) {
      expect(isUnsettled(backfill({ status, completed_at: null }))).toBe(false);
    }
    // ...a cancelled jobs backfill, which has nothing out there to wait for...
    expect(
      isUnsettled(backfill({ status: "cancelled", completed_at: null })),
    ).toBe(false);
    // ...and a time written on one that still says it runs.
    expect(
      isUnsettled(
        backfill({ status: "running", completed_at: "2026-11-23T10:05:00Z" }),
      ),
    ).toBe(false);
  });

  it("reads a jobs backfill every few seconds and a provider batch every half minute", () => {
    expect(backfillPollMs(backfill())).toBe(BACKFILL_POLL_MS);
    expect(backfillPollMs(backfill({ mode: "provider_batch" }))).toBe(
      BACKFILL_BATCH_POLL_MS,
    );
    expect(BACKFILL_POLL_MS).toBeGreaterThanOrEqual(3000);
    expect(BACKFILL_BATCH_POLL_MS).toBeGreaterThanOrEqual(30_000);
  });

  it("names the status, and a cancel still ending as cancelling", () => {
    expect(backfillStatusLabel(backfill())).toBe("Running");
    expect(
      backfillStatusLabel(
        backfill({ status: "completed", completed_at: "2026-11-23T10:05:00Z" }),
      ),
    ).toBe("Completed");
    expect(
      backfillStatusLabel(
        backfill({ mode: "provider_batch", status: "cancelled" }),
      ),
    ).toBe("Cancelling");
    expect(
      backfillStatusLabel(
        backfill({ status: "cancelled", completed_at: "2026-11-23T10:05:00Z" }),
      ),
    ).toBe("Cancelled");
    expect(
      backfillStatusLabel(
        backfill({ status: "failed", completed_at: "2026-11-23T10:05:00Z" }),
      ),
    ).toBe("Failed");
  });

  it("counts what settled of the total", () => {
    const b = backfill({ total: 4, done: 2, failed: 1 });
    expect(progressText(b)).toBe("2 of 4 scored, 1 failed");
    expect(settledPercent(b)).toBe(75);
    expect(progressText(backfill({ total: 3, done: 3 }))).toBe("3 of 3 scored");
    expect(settledPercent(backfill({ total: 0 }))).toBe(0);
  });

  it("says what a backfill is doing in each mode, and how it ended", () => {
    expect(phaseText(backfill())).toMatch(/a job for each call/);
    expect(phaseText(backfill({ mode: "provider_batch" }))).toBe(
      "Preparing the provider's batch.",
    );
    expect(
      phaseText(backfill({ mode: "provider_batch", submitted: true })),
    ).toMatch(/Waiting for the provider's batch.*every five minutes/);
    expect(
      phaseText(backfill({ status: "cancelled", mode: "provider_batch" })),
    ).toMatch(/Cancelling: the provider is asked to stop its batch/);
    expect(
      phaseText(
        backfill({ status: "cancelled", completed_at: "2026-11-23T10:05:00Z" }),
      ),
    ).toMatch(/Cancelled: what had been scored stays/);
    expect(
      phaseText(
        backfill({ status: "completed", completed_at: "2026-11-23T10:05:00Z" }),
      ),
    ).toMatch(/Completed: the shadow rows are in the comparison/);
    expect(
      phaseText(
        backfill({
          status: "completed",
          completed_at: "2026-11-23T10:05:00Z",
          error_code: "llm_refused",
        }),
      ),
    ).toBe("Completed, some calls could not be scored.");
  });

  it.each([
    ["", ""],
    ["llm_refused", /declined to answer this text/],
    ["llm_daily_cap_reached", /daily request cap/],
    ["provider_batch_expired", /expire/],
    ["provider_batch_timeout", /48 hours/],
    ["provider_batch_submit_unknown", /never sent twice/],
    ["provider_batch_item_missing", /unanswered/],
    ["model_disabled", /disabled this model/],
    ["worker_stopped", /worker submitting the provider's batch stopped/],
    ["something_new", "A call failed (something_new)."],
  ])("words a backfill's first failure %j", (code, text) => {
    const said = backfillErrorText(code);
    if (typeof text === "string") {
      expect(said).toBe(text);
    } else {
      expect(said).toMatch(text);
    }
  });
});

describe("a backfill's refusals", () => {
  it.each([
    ["backfill_changed", /changed since the estimate.*estimate again/],
    ["backfill_empty", /nothing to score in this range/],
    ["backfill_too_large_for_batch", /too large for one provider batch/],
    ["backfill_mode_unsupported", /only an Anthropic or a Google model can/],
    ["consent_missing", /No owner has consented/],
    ["llm_daily_cap_reached", /fewer requests left today/],
    ["backfill_in_progress", /already being scored over this campaign/],
    ["backfill_not_running", /no longer running/],
    ["llm_refused", /declined to answer/],
    ["not_found", /not one your organization may use/],
  ])("words %s", (code, text) => {
    expect(backfillRefusal(refusal(code))).toMatch(text);
  });

  it("leaves any other refusal in the API's words", () => {
    expect(backfillRefusal(refusal("rate_limited"))).toBe("rate_limited title");
  });

  it("knows which refusals make an estimate worthless", () => {
    for (const code of [
      "backfill_changed",
      "backfill_empty",
      "backfill_too_large_for_batch",
      "backfill_mode_unsupported",
      "consent_missing",
      "llm_daily_cap_reached",
    ]) {
      expect(estimateOutdated(refusal(code))).toBe(true);
    }
    expect(estimateOutdated(refusal("backfill_in_progress"))).toBe(false);
    expect(estimateOutdated(refusal("rate_limited"))).toBe(false);
    expect(estimateOutdated(null)).toBe(false);
  });

  it("points a 422 at the form's field", () => {
    expect(
      estimateFieldRefusal(
        refusal("invalid_input", [{ field: "limit", message: "1 to 10000" }]),
      ),
    ).toEqual({ field: "limit", message: "The limit is 1 to 10,000 calls." });
    expect(
      estimateFieldRefusal(
        refusal("invalid_input", [{ field: "range_to", message: "x" }]),
      )?.field,
    ).toBe("to");
    expect(estimateFieldRefusal(refusal("backfill_empty"))).toBeNull();
  });

  it("points the API's refusal of the mode at the mode, in the code's words", () => {
    // The API's 422 `backfill_mode_unsupported` names the `mode` field.
    expect(
      estimateFieldRefusal(
        refusal("backfill_mode_unsupported", [
          { field: "mode", message: "use `jobs` for this model version" },
        ]),
      ),
    ).toEqual({
      field: "mode",
      message: expect.stringMatching(/only an Anthropic or a Google model can/),
    });
    expect(
      estimateFieldRefusal(
        refusal("invalid_input", [
          { field: "mode", message: "jobs or provider_batch" },
        ]),
      )?.message,
    ).toBe("Choose one job per call, or the provider's batch interface.");
  });
});
