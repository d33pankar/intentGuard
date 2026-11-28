# @intentguard/api-client

Generated TypeScript clients. Sources of truth are the API's OpenAPI documents:
`openapi.json` (`/api/v1`, Django Ninja) and `openapi-auth.json` (`/api/auth`,
django-allauth headless). Both files and `src/generated*/` are produced by
`just gen-client` and checked in so the web app builds without the API
running. CI fails when they are stale.

- `import { systemHealth, meGet, ... } from "@intentguard/api-client"` for the v1 API
- `import { auth } from "@intentguard/api-client"` for the authentication API
