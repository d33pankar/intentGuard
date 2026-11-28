import { defineConfig, type UserConfig } from "@hey-api/openapi-ts";

const plugins = (runtimeConfigPath: string): UserConfig["plugins"] => [
  "@hey-api/typescript",
  "@hey-api/sdk",
  { name: "@hey-api/client-fetch", runtimeConfigPath },
  "@tanstack/react-query",
];

// Two contracts, two outputs: the IntentGuard API (/api/v1, Django Ninja) and
// the authentication API (/api/auth, django-allauth headless).
const jobs: UserConfig[] = [
  {
    input: "./openapi.json",
    output: { path: "./src/generated", clean: true },
    plugins: plugins("./src/runtime"),
  },
  {
    input: "./openapi-auth.json",
    output: { path: "./src/generated-auth", clean: true },
    plugins: plugins("./src/runtime"),
  },
];

export default defineConfig(jobs as unknown as UserConfig);
