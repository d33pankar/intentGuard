import type { NextConfig } from "next";

const apiInternalUrl = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  output: "standalone",
  transpilePackages: ["@intentguard/api-client"],
  // Off: `next dev` prints every request that matches a route with its full
  // URL, and three carry a credential (ADR-0015): /signup?token=<invitation
  // token>, /account/verify-email/<key> and /account/password/reset/key/<key>.
  // The counterpart of uvicorn's --no-access-log in `just dev-api`; the
  // standalone server the stack runs logs no requests. Next prints a Server
  // Function call under its request line, so those go too (the app has none);
  // the other logging options keep Next's defaults. Next's dev trace file
  // (.next/dev/trace) still records each URL (ADR-0015).
  logging: { incomingRequests: false },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  // Emulates the single origin the reverse proxy provides in every other
  // environment: the browser only ever talks to this host. Only in `next dev`:
  // a built server stands behind the reverse proxy, which routes /api and
  // /internal itself, fences the admin and names the client's address
  // (ADR-0040). A rewrite there would be a second way to the API, past both.
  async rewrites() {
    if (process.env.NODE_ENV !== "development") {
      return [];
    }
    return [
      { source: "/api/:path*", destination: `${apiInternalUrl}/api/:path*` },
      {
        source: "/internal/:path*",
        destination: `${apiInternalUrl}/internal/:path*`,
      },
    ];
  },
};

export default nextConfig;
