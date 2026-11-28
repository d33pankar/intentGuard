import "server-only";
import { type MeOut, meGet } from "@intentguard/api-client";
import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { connection } from "next/server";
import { cache } from "react";
import { apiClient } from "@/lib/api/server";
import { REQUEST_PATH_HEADER, safeNext } from "@/lib/safe-next";

/**
 * The signed-in user with memberships, or null. One API call per request.
 * `connection()` marks this request-time only, so prerendering never reaches
 * the fetch; only network failures are swallowed.
 */
export const getSession = cache(async (): Promise<MeOut | null> => {
  await connection();
  const client = await apiClient();
  try {
    const { data, response } = await meGet({ client });
    if (!response?.ok || !data?.data) {
      return null;
    }
    return data.data;
  } catch {
    return null;
  }
});

/**
 * The signed-in user, or a redirect to sign-in that returns afterwards to
 * `next`: by default the requested path and query, which the proxy forwards
 * in a request header, else the dashboard. Only same-origin paths are used.
 * The request is read only on the way to sign-in, after `getSession()` has
 * made this request-time; a valid session costs nothing extra.
 */
export async function requireSession(next?: string): Promise<MeOut> {
  const me = await getSession();
  if (!me) {
    const requested = next ?? (await headers()).get(REQUEST_PATH_HEADER);
    redirect(`/login?next=${encodeURIComponent(safeNext(requested))}`);
  }
  return me;
}

export function activeMembership(me: MeOut) {
  return me.memberships.find((m) => m.id === me.active_membership_id) ?? null;
}
