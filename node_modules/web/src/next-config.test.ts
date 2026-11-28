// @vitest-environment node
import { IncomingMessage, ServerResponse } from "node:http";
import { Socket } from "node:net";
import { stripVTControlCharacters } from "node:util";
import type { NextConfig } from "next";
import {
  NodeNextRequest,
  NodeNextResponse,
} from "next/dist/server/base-http/node";
import { logRequests } from "next/dist/server/dev/log-requests";
import { afterEach, describe, expect, it, vi } from "vitest";
import nextConfig from "../next.config";

/**
 * The app routes whose URL carries a credential (ADR-0015): the invitation
 * token, the email-verification key and the password-reset key, shaped like
 * real ones.
 */
const CREDENTIAL_URLS = [
  "/signup?token=Zq3vT8xLk2-Nw_R5sYb7Hc", // gitleaks:allow (made up)
  "/account/verify-email/MQ:1w9xYz:Hk3bS0q7Vb2eWqk",
  "/account/password/reset/key/2a-cz4k1q-0f6b1c2d3e4f5a6b7c8d",
];

/**
 * What `next dev` prints once a GET of `url` that matched an app route has
 * answered 200, under `logging` as next.config sets it. The dev server's
 * request handler (next/dist/server/dev/next-dev-server.js) hands every such
 * request to Next's own logRequests unless `logging` is false. Next fills the
 * options left out with its defaults, and none of those decides this line.
 * Colour codes are dropped: Next colours the line when the environment asks
 * for colour (CI sets FORCE_COLOR).
 */
function devRequestLog(url: string, logging: NextConfig["logging"]): string {
  const raw = new IncomingMessage(new Socket());
  raw.method = "GET";
  raw.url = url;
  const response = new NodeNextResponse(new ServerResponse(raw));
  response.statusCode = 200;
  const write = vi
    .spyOn(process.stdout, "write")
    .mockImplementation(() => true);
  try {
    const start = process.hrtime.bigint();
    if (logging !== false) {
      logRequests(
        new NodeNextRequest(raw),
        response,
        logging ?? {},
        start,
        process.hrtime.bigint(),
        undefined,
        undefined,
        undefined,
        undefined,
      );
    }
    return stripVTControlCharacters(
      write.mock.calls.map(([chunk]) => String(chunk)).join(""),
    );
  } finally {
    write.mockRestore();
  }
}

describe("next.config", () => {
  // Shows that devRequestLog captures what Next prints, so the test below
  // cannot pass on output it never saw.
  it.each(
    CREDENTIAL_URLS,
  )("would let next dev print %s, query string included, with no logging option", (url) => {
    expect(devRequestLog(url, undefined)).toContain(`GET ${url} 200 in `);
  });

  it.each(
    CREDENTIAL_URLS,
  )("keeps next dev from printing the request line for %s", (url) => {
    expect(devRequestLog(url, nextConfig.logging)).toBe("");
  });

  it("leaves the rest of Next's development logging at its defaults", () => {
    // `logging: false` would also stop the browser console forwarded to the
    // terminal and the fetch cache warnings; an option left out keeps Next's
    // default.
    const { logging } = nextConfig;
    expect(logging).not.toBe(false);
    expect(
      Object.keys(logging || {}).filter(
        (option) => option !== "incomingRequests",
      ),
    ).toEqual([]);
  });
});

/**
 * The reverse proxy fences the admin (`/internal/admin/`, ADR-0040) and names the
 * client's address for the login limits. Both hold only if the proxy is the one way to
 * the API. A rewrite in a built server would be a second way: Caddy sends every path it
 * does not recognise here, and this server would pass on whatever it reads as
 * `/internal/...` or `/api/...`, with no fence and no client address.
 */
describe("next.config rewrites", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  async function rewrites() {
    return (await nextConfig.rewrites?.()) as { source: string }[];
  }

  it("gives next dev the single origin the reverse proxy gives everywhere else", async () => {
    vi.stubEnv("NODE_ENV", "development");
    expect((await rewrites()).map((rule) => rule.source)).toEqual([
      "/api/:path*",
      "/internal/:path*",
    ]);
  });

  it.each([
    "production",
    "test",
    "",
  ])("passes nothing on to the API from a server that is not next dev (NODE_ENV=%s)", async (mode) => {
    vi.stubEnv("NODE_ENV", mode);
    expect(await rewrites()).toEqual([]);
  });
});
