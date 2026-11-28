import type { MeOut } from "@intentguard/api-client";

/** A signed-in user whose one membership, the active one, has `role` in the "lab" organization. */
export function signedInAs(role: string): MeOut {
  return {
    user: {
      id: "u-1",
      email: "a@example.com",
      display_name: "",
      is_staff: false,
    },
    memberships: [
      {
        id: "m-1",
        role,
        org: {
          id: "o-1",
          name: "Lab",
          slug: "lab",
          default_region: "IN",
          validation_policy: "lenient",
          retention_days: null,
          review_sla_hours: 48,
          training_consent: false,
          data_origin: "real",
          mask_pii: false,
          inbox_enabled: false,
          inbox_prefix: "inbox/o-1/",
          inbox_scanned_at: null,
          created_at: "2026-10-30T10:00:00Z",
        },
      },
    ],
    active_membership_id: "m-1",
  };
}

/** Each role, and whether the permissions table lets it read the audit log (`audit.view`). */
export const AUDIT_VIEWERS: readonly [string, boolean][] = [
  ["owner", true],
  ["admin", true],
  ["analyst", false],
  ["reviewer", false],
  ["researcher", false],
];

/**
 * Each role, and whether the permissions table lets it submit calls and
 * contact attempts (`communications.ingest`).
 */
export const INGESTERS: readonly [string, boolean][] = [
  ["owner", true],
  ["admin", true],
  ["analyst", true],
  ["reviewer", false],
  ["researcher", false],
];

/** Each role, and whether the permissions table lets it record verdicts (`reviews.decide`). */
export const REVIEWERS: readonly [string, boolean][] = [
  ["owner", true],
  ["admin", true],
  ["analyst", false],
  ["reviewer", true],
  ["researcher", false],
];

/**
 * Each role, and whether the permissions table lets it download decisions,
 * status and attempts as files (`data.export`, ADR-0023).
 */
export const EXPORTERS: readonly [string, boolean][] = [
  ["owner", true],
  ["admin", true],
  ["analyst", true],
  ["reviewer", false],
  ["researcher", false],
];

/**
 * Each role, and whether the permissions table lets it merge two customers
 * after a conflict resolved as the same customer (`customers.merge`).
 */
export const MERGERS: readonly [string, boolean][] = [
  ["owner", true],
  ["admin", true],
  ["analyst", false],
  ["reviewer", false],
  ["researcher", false],
];

/**
 * Each role, and whether the permissions table lets it annotate
 * (`datasets.annotate`, ADR-0029): everyone but analysts.
 */
export const ANNOTATORS: readonly [string, boolean][] = [
  ["owner", true],
  ["admin", true],
  ["analyst", false],
  ["reviewer", true],
  ["researcher", true],
];

/**
 * Each role, and whether the permissions table lets it manage research:
 * create and close annotation tasks, settle disputes, read agreement and
 * cut dataset versions (`research.manage`).
 */
export const RESEARCHERS: readonly [string, boolean][] = [
  ["owner", true],
  ["admin", true],
  ["analyst", false],
  ["reviewer", false],
  ["researcher", true],
];

/**
 * Each role, and whether the permissions table lets it promote and demote
 * the organization's model versions (`models.promote`, ADR-0030).
 */
export const PROMOTERS: readonly [string, boolean][] = [
  ["owner", true],
  ["admin", true],
  ["analyst", false],
  ["reviewer", false],
  ["researcher", false],
];

/**
 * Each role, and whether the permissions table lets it list, add, test and
 * revoke LLM provider credentials (`credentials.manage`, ADR-0036).
 */
export const CREDENTIAL_MANAGERS: readonly [string, boolean][] = [
  ["owner", true],
  ["admin", true],
  ["analyst", false],
  ["reviewer", false],
  ["researcher", false],
];

/**
 * Each role, and whether the permissions table lets it consent to sending
 * customers' words to an LLM host (`egress.consent`, ADR-0036): owners only.
 */
export const CONSENTERS: readonly [string, boolean][] = [
  ["owner", true],
  ["admin", false],
  ["analyst", false],
  ["reviewer", false],
  ["researcher", false],
];
