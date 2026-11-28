import type { CustomerStatusOut } from "@intentguard/api-client";

/**
 * A customer-campaign status row as the API returns it (ADR-0021): Asha,
 * MID-000007, in the Gold Card's default campaign, with nothing recorded
 * beyond what `fields` says. Every row names its id and status.
 */
export function statusRow(
  fields: Pick<CustomerStatusOut, "id" | "status"> & Partial<CustomerStatusOut>,
): CustomerStatusOut {
  return {
    customer: {
      id: "u1",
      mid: "MID-000007",
      full_name: "Asha",
      merged_into_mid: null,
    },
    campaign: {
      id: "c1",
      name: "Default",
      product_id: "p1",
      product_name: "Gold Card",
    },
    resolution: null,
    attempts_total: 0,
    attempts_successful: 0,
    attempts_failed: 0,
    first_contacted_at: null,
    last_contacted_at: null,
    last_attempt_at: null,
    last_outcome: null,
    communications_total: 0,
    last_communication_at: null,
    last_communication_status: null,
    decision_id: null,
    decision_version: null,
    decision_status: null,
    decision_source: null,
    engine_resolution: null,
    to_stop: null,
    aggregate_score: null,
    decided_at: null,
    created_at: "2026-10-31T08:00:00Z",
    updated_at: "2026-10-31T10:00:00Z",
    waiting: [],
    ...fields,
  };
}
