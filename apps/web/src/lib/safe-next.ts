/**
 * Where sign-in returns to (`/login?next=…`). The value comes from the URL or
 * from a request header, so it is untrusted: only a path on this origin is
 * used, anything else becomes the fallback. Shared by the server-side session
 * guard and the login form, so the rule cannot drift between them.
 */

/** Where sign-in lands when no usable `next` was given. */
export const DEFAULT_NEXT = "/dashboard";

/**
 * Request header in which the proxy forwards the requested path and query, so
 * the session guard can send a signed-out visitor back to the page they asked
 * for. The proxy overwrites it on every request it lets through.
 */
export const REQUEST_PATH_HEADER = "x-ig-path";

// C0 controls, DEL and C1 controls. URL parsers silently drop tabs and
// newlines, which would turn "/\t/evil.example" into "//evil.example".
const CONTROL_CHARACTER = /\p{Cc}/u;

// Any origin will do: a same-origin path resolved against it keeps it.
const PROBE_ORIGIN = "http://next.invalid";

/**
 * `candidate` when it is a same-origin relative path, otherwise `fallback`.
 * A safe path starts with exactly one "/" (never "//" or "/\", which browsers
 * read as a different host), so it carries no scheme, and has no control
 * characters.
 */
export function safeNext(
  candidate: string | null | undefined,
  fallback: string = DEFAULT_NEXT,
): string {
  if (
    !candidate?.startsWith("/") ||
    candidate[1] === "/" ||
    candidate[1] === "\\" ||
    CONTROL_CHARACTER.test(candidate)
  ) {
    return fallback;
  }
  return staysOnOrigin(candidate) ? candidate : fallback;
}

/** Second opinion from the URL parser that will resolve the navigation. */
function staysOnOrigin(path: string): boolean {
  try {
    return new URL(path, PROBE_ORIGIN).origin === PROBE_ORIGIN;
  } catch {
    return false;
  }
}
