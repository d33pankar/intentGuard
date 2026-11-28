# ADR-0001: Monorepo with uv and npm workspaces

Status: accepted · Date: 2026-10-29

## Context
One product with a Python backend and a TypeScript frontend that share an API contract.

## Decision
A single repository: `apps/api` (Python, uv workspace member), `apps/web` (Next.js, npm workspace member), `packages/api-client` (generated). One lockfile per ecosystem at the root. No Turborepo until the TypeScript side has more than one application.

npm is used rather than pnpm: it ships with Node, the team's other repositories use npm workspaces, and pnpm's strict `node_modules` layout is not worth a second tool for a workspace of this size.

## Consequences
One PR per feature across UI and API; one CI pipeline; the OpenAPI contract is checked on every change.
