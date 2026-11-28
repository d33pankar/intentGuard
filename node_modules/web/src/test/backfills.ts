import type { BackfillEstimateOut, BackfillOut } from "@intentguard/api-client";

/*
 * Fixtures for the backfill screens (ADR-0036, slice 4.11): an estimate as
 * `backfills_estimate` answers it, and a backfill as the API reads it.
 */

export function estimate(
  fields: Partial<BackfillEstimateOut> = {},
): BackfillEstimateOut {
  return {
    count: 3,
    requests: 3,
    characters: 1200,
    characters_sampled: false,
    request_bytes: 5000,
    cap_remaining: 197,
    consent_granted: true,
    batch_supported: false,
    fits_one_batch: true,
    count_token: "token-3",
    ...fields,
  };
}

export function backfill(fields: Partial<BackfillOut> = {}): BackfillOut {
  return {
    id: "b1",
    model_version_id: "m9",
    campaign_id: "c1",
    prompt_style: "",
    range_from: "2026-10-24T00:00:00Z",
    range_to: "2026-11-23T00:00:00Z",
    limit: 100,
    mode: "jobs",
    status: "running",
    total: 3,
    done: 0,
    failed: 0,
    error_code: "",
    submitted: false,
    submitted_at: null,
    last_polled_at: null,
    completed_at: null,
    created_at: "2026-11-23T10:00:00Z",
    created_by: {
      id: "u1",
      email: "owner@lab.test",
      display_name: "",
      is_staff: false,
    },
    ...fields,
  };
}
