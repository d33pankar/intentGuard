import { auth } from "@intentguard/api-client";

type Result<T> =
  | { ok: true; data: T }
  | { ok: false; status: number; error: unknown };

async function wrap<T>(
  call: Promise<{ data?: T; error?: unknown; response?: Response }>,
): Promise<Result<T>> {
  const { data, error, response } = await call;
  if (response?.ok && data !== undefined) {
    return { ok: true, data };
  }
  return { ok: false, status: response?.status ?? 0, error };
}

export function login(email: string, password: string) {
  return wrap(
    auth.postApiAuthBrowserV1AuthLogin({ body: { email, password } }),
  );
}

/**
 * Ends the session; true once it is gone. allauth answers 401 when no session
 * remains, so that is the success case. A network failure (the client returns
 * it rather than throwing), a refused CSRF check or a server error leaves the
 * session in place.
 */
export async function logout(): Promise<boolean> {
  const { response } = await auth.deleteApiAuthBrowserV1AuthSession();
  return response?.status === 401 || response?.ok === true;
}

export function verifyEmail(key: string) {
  return wrap(auth.postApiAuthBrowserV1AuthEmailVerify({ body: { key } }));
}

export function requestPasswordReset(email: string) {
  return wrap(
    auth.postApiAuthBrowserV1AuthPasswordRequest({ body: { email } }),
  );
}

export function resetPassword(key: string, password: string) {
  return wrap(
    auth.postApiAuthBrowserV1AuthPasswordReset({ body: { key, password } }),
  );
}

/** Pending flows allauth reports on 401 (e.g. verify_email before the first login). */
export function pendingFlows(error: unknown): string[] {
  const data = (
    error as { data?: { flows?: { id: string; is_pending?: boolean }[] } }
  )?.data;
  return (data?.flows ?? []).filter((f) => f.is_pending).map((f) => f.id);
}
