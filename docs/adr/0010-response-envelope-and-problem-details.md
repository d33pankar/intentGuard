# ADR-0010: Response envelope and problem details

Status: accepted · Date: 2026-10-29

## Decision
Every `/api/v1` response is `{ success, data, error, meta }`. Errors carry RFC 9457 fields (`code`, `title`, `detail`, `fields`) with a documented, stable set of codes. Pagination is cursor-based through `meta.next_cursor`.

## Consequences
One shape for the generated client to handle; no stack traces or SQL in responses.

## Note (2026-10-31)
Only `customers_list`, `communications_list`, `decisions_list` and
`dashboard_results` are paginated: their `data` is a page, `data.items`
next to the cursor in `data.next_cursor`. Every other list returns `data`
as a plain array. `meta.next_cursor` is still in the envelope schema and is
always null.
