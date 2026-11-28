import { client as apiClient, auth, systemCsrf } from "@intentguard/api-client";
import { CSRF_HEADER, csrfToken } from "@/lib/csrf";

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);
let configured = false;
let tokenFromServer: string | null = null;

/**
 * Django only sets the CSRF cookie on responses it renders; the app's pages are
 * rendered by Next.js, so the first mutating request primes it through
 * GET /api/v1/csrf, which also returns the token for clients that cannot read
 * cookies.
 */
async function ensureCsrfToken(): Promise<string | null> {
  const fromCookie = csrfToken();
  if (fromCookie) {
    return fromCookie;
  }
  if (!tokenFromServer) {
    const { data } = await systemCsrf({ client: apiClient });
    tokenFromServer = data?.data?.csrf_token ?? null;
  }
  return csrfToken() ?? tokenFromServer;
}

/**
 * The shared browser clients (IntentGuard API and the auth API): same-origin,
 * cookies included, CSRF header attached to every mutating request. Idempotent.
 */
export function configureBrowserClient() {
  if (configured) {
    return apiClient;
  }
  for (const client of [apiClient, auth.client]) {
    client.setConfig({ baseUrl: "", credentials: "include" });
    client.interceptors.request.use(async (request) => {
      if (!SAFE_METHODS.has(request.method.toUpperCase())) {
        const token = await ensureCsrfToken();
        if (token) {
          request.headers.set(CSRF_HEADER, token);
        }
      }
      return request;
    });
  }
  configured = true;
  return apiClient;
}
