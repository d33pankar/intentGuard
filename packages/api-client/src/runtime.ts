import type { CreateClientConfig } from "./generated/client.gen";

/**
 * Runtime defaults for the generated client. Generated URLs already include
 * the `/api/v1` prefix, so baseUrl is an origin (or empty for same-origin).
 * The web app overrides it per environment: server-side fetches forward
 * cookies, browser fetches stay same-origin and attach the CSRF header.
 */
export const createClientConfig: CreateClientConfig = (config) => ({
  ...config,
  baseUrl: config?.baseUrl ?? "",
  credentials: "include",
});
