import type {
  AssignmentOut,
  ConflictCandidateOut,
  ConflictOut,
  ConflictQueueItemOut,
} from "@intentguard/api-client";

const HOUR = 3_600_000;

/** A customer an identity conflict points at, with nothing beyond what `fields` says. */
export function candidate(
  fields: Pick<ConflictCandidateOut, "mid"> & Partial<ConflictCandidateOut>,
): ConflictCandidateOut {
  return {
    id: `u-${fields.mid}`,
    full_name: "",
    identifiers: [],
    merged_into_mid: null,
    ...fields,
  };
}

/** Asha, MID-000007, known by her phone. */
export const ASHA = candidate({
  mid: "MID-000007",
  full_name: "Asha",
  identifiers: [
    {
      kind: "phone",
      value: "+91 98765 43210",
      normalized: "+919876543210",
      position: 1,
    },
  ],
});

/** Asha K, MID-000008, known by her email. */
export const ASHA_K = candidate({
  mid: "MID-000008",
  full_name: "Asha K",
  identifiers: [
    {
      kind: "email",
      value: "asha.k@example.com",
      normalized: "asha.k@example.com",
      position: 1,
    },
  ],
});

/**
 * An open identity conflict as the API returns it (ADR-0022): Asha's phone
 * submitted with Asha K's email from a call upload, with nothing recorded
 * beyond what `fields` says.
 */
export function conflict(fields: Partial<ConflictOut> = {}): ConflictOut {
  return {
    id: "f1",
    submitted: {
      phone: "+91 98765 43210",
      email: "asha.k@example.com",
      full_name: "Asha Kumar",
      address: "",
    },
    candidate_mids: [ASHA.mid, ASHA_K.mid],
    candidates: [ASHA, ASHA_K],
    status: "open",
    verdict: "",
    survivor_mid: null,
    resolution: "",
    source: "communication",
    resolved_at: null,
    created_at: "2026-11-01T09:00:00Z",
    ...fields,
  };
}

/** The conflict resolved as the same customer, Asha surviving; Asha K not merged yet. */
export function sameCustomer(fields: Partial<ConflictOut> = {}): ConflictOut {
  return conflict({
    status: "resolved",
    verdict: "same_customer",
    survivor_mid: ASHA.mid,
    resolution: "Same person: a new email.",
    resolved_at: "2026-11-01T10:00:00Z",
    ...fields,
  });
}

/** A conflict assignment held by member `assigneeId`. */
export function conflictAssignment(
  assigneeId: string,
  assigneeDisplay: string,
): AssignmentOut {
  return {
    id: `as-${assigneeId}`,
    subject_kind: "conflict",
    customer_id: null,
    campaign_id: null,
    window_id: "",
    conflict_id: "f1",
    assignee_id: assigneeId,
    assignee_display: assigneeDisplay,
    assigned_by_id: assigneeId,
    created_at: "2026-11-01T09:30:00Z",
  };
}

/**
 * A conflict as a queue item: it entered the queue 3 h 20 min ago, under a
 * 48-hour SLA, and nobody has taken it.
 */
export function conflictItem(
  fields: Partial<ConflictQueueItemOut> = {},
): ConflictQueueItemOut {
  const entered = Date.now() - 3 * HOUR - 20 * 60_000;
  return {
    conflict: conflict({ created_at: new Date(entered).toISOString() }),
    entered_at: new Date(entered).toISOString(),
    due_at: new Date(entered + 48 * HOUR).toISOString(),
    overdue: false,
    assignment: null,
    ...fields,
  };
}

/** One page of a queue, the last. */
export function queuePage<T>(items: T[]) {
  return { success: true, data: { items, next_cursor: null } };
}
