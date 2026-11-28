import "server-only";
import { type Client, createClient } from "@intentguard/api-client";
import { cookies } from "next/headers";
import { serverEnv } from "@/lib/env.server";

/**
 * A request-scoped client for Server Components and Route Handlers. It talks
 * to the API over the internal URL and forwards the caller's cookies so Django
 * sees the session. Never share the returned client across requests.
 */
export async function apiClient(): Promise<Client> {
  const cookieHeader = (await cookies()).toString();
  return createClient({
    baseUrl: serverEnv.API_INTERNAL_URL,
    credentials: "include",
    headers: cookieHeader ? { cookie: cookieHeader } : {},
    cache: "no-store",
  });
}
