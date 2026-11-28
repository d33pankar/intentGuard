/**
 * Mirror of the backend role → permission table (`intentguard.domain.auth`).
 * The API is the authority; this only decides which controls to render.
 */

export const PERMISSIONS = [
  "org.view",
  "org.update",
  "members.manage",
  "api_keys.manage",
  "communications.ingest",
  "reviews.decide",
  "research.manage",
  "catalog.manage",
  "audit.view",
  // Merge two customers after a conflict resolved as the same customer (ADR-0022).
  "customers.merge",
  // Download decisions, status and attempts as files; owners, admins and analysts (ADR-0023).
  "data.export",
  // Label communications in annotation tasks; everyone but analysts (ADR-0029).
  "datasets.annotate",
  // Promote a candidate model version to active, or demote one; owners and admins (ADR-0030).
  "models.promote",
  // LLM provider credentials: list, add, test and revoke; owners and admins (ADR-0036).
  "credentials.manage",
  // Consent to sending customers' words to an LLM host; owners only (ADR-0036).
  "egress.consent",
] as const;

export type Permission = (typeof PERMISSIONS)[number];

const EVERYONE: readonly Permission[] = ["org.view"];

/** What only an owner holds: consent to send text out of the stack (ADR-0036). */
const OWNER_ONLY: readonly Permission[] = ["egress.consent"];

const ROLE_PERMISSIONS: Record<string, readonly Permission[]> = {
  owner: PERMISSIONS,
  admin: PERMISSIONS.filter((p) => !OWNER_ONLY.includes(p)),
  analyst: [...EVERYONE, "communications.ingest", "data.export"],
  reviewer: [...EVERYONE, "reviews.decide", "datasets.annotate"],
  researcher: [...EVERYONE, "research.manage", "datasets.annotate"],
};

export function can(
  role: string | null | undefined,
  permission: Permission,
): boolean {
  if (!role) {
    return false;
  }
  return (ROLE_PERMISSIONS[role] ?? []).includes(permission);
}
