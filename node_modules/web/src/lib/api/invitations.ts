import "server-only";
import {
  type InvitationPublicOut,
  invitationsLookup,
} from "@intentguard/api-client";
import { apiClient } from "@/lib/api/server";

/**
 * What looking up an invitation link's token found: the pending invitation,
 * the API's refusal of the token, or no verdict at all because the API could
 * not answer just now (the link may still be good, so a retry may work).
 */
export type InvitationLookup =
  | { status: "found"; invitation: InvitationPublicOut }
  | { status: "refused" }
  | { status: "unavailable" };

/**
 * How the API refuses a token: 404 when it is unknown, expired, revoked or
 * used, 422 when it is malformed.
 */
const REFUSALS = new Set([404, 422]);

/**
 * Looks up the pending invitation an invitation link's token names. Only the
 * API's refusals (404, 422) mean the token is no good; anything else that
 * keeps it from answering, a network error, a 429, a 5xx or a reply without
 * the invitation, is `unavailable`. The token is a credential, so it travels
 * in the body of a POST, never in a URL (ADR-0015). Called from the server
 * with no CSRF token, which the lookup route does not ask for: a lookup
 * writes nothing.
 */
export async function lookupInvitation(
  token: string,
): Promise<InvitationLookup> {
  const client = await apiClient();
  // A request that fails leaves no response: the client returns the error
  // instead of throwing it.
  const { data, response } = await invitationsLookup({
    client,
    body: { token },
  });
  if (response?.ok && data?.data) {
    return { status: "found", invitation: data.data };
  }
  if (response && REFUSALS.has(response.status)) {
    return { status: "refused" };
  }
  return { status: "unavailable" };
}
