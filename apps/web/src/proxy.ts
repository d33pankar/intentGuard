import { type NextRequest, NextResponse } from "next/server";
import { REQUEST_PATH_HEADER } from "@/lib/safe-next";

/**
 * Cheap route guard: redirect to /login when no session cookie is present.
 * Django remains the authority; a stale cookie passes here, and the page's
 * session check sends it to /login instead. So that check can return the
 * visitor to the page they asked for, every request let through carries its
 * path and query in a request header (replacing any value the client sent).
 */
const SESSION_COOKIES = ["ig_session", "__Host-ig_session"];
const PUBLIC_PREFIXES = ["/login", "/signup", "/account"];

export default function proxy(request: NextRequest): NextResponse {
  const { pathname, search } = request.nextUrl;
  const requested = `${pathname}${search}`;
  const isPublic = PUBLIC_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
  if (isPublic || SESSION_COOKIES.some((name) => request.cookies.has(name))) {
    return forward(request, requested);
  }
  const url = request.nextUrl.clone();
  url.pathname = "/login";
  url.search = "";
  url.searchParams.set("next", requested);
  return NextResponse.redirect(url);
}

/** Lets the request through with the requested path and query attached. */
function forward(request: NextRequest, requested: string): NextResponse {
  const headers = new Headers(request.headers);
  headers.set(REQUEST_PATH_HEADER, requested);
  return NextResponse.next({ request: { headers } });
}

export const config = {
  matcher: [
    "/((?!api|internal|_next/static|_next/image|favicon.ico|.*\\..*).*)",
  ],
};
