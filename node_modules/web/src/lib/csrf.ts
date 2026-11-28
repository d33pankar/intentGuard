/** Django's CSRF cookie is readable on purpose; the token travels in a header. */
export const CSRF_COOKIE = "ig_csrf";
export const CSRF_HEADER = "X-CSRFToken";

export function readCookie(name: string, cookieString: string): string | null {
  for (const part of cookieString.split(";")) {
    const [rawKey, ...rest] = part.split("=");
    if (rawKey?.trim() === name) {
      return decodeURIComponent(rest.join("=").trim());
    }
  }
  return null;
}

export function csrfToken(): string | null {
  if (typeof document === "undefined") {
    return null;
  }
  return readCookie(CSRF_COOKIE, document.cookie);
}
