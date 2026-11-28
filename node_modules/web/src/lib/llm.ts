import type {
  EgressConsentOut,
  LlmCredentialOut,
  LlmCredentialTestOut,
} from "@intentguard/api-client";
import { z } from "zod";
import { fieldMessages, problemCode, problemMessage } from "@/lib/api/errors";
import { formatDate, labelOf } from "@/lib/format";

/*
 * LLM providers as the screens say them (ADR-0036): an organization's
 * credentials, an owner's consent per host, the outcome of a call, and
 * what each refusal means. The API is the authority; these mirror its
 * bounds and word its codes. Nothing here holds or repeats a secret.
 */

/** The settings section that lists the credentials and the consents. */
export const LLM_PROVIDERS_HREF = "/settings/llm-providers";

/**
 * The providers a credential may name (`orgs.models.Provider`). An
 * OpenAI-compatible endpoint is any that speaks the protocol, and its key is
 * optional; Anthropic and Google are the vendors' own APIs, so they need a
 * key, and the form starts at their endpoint (`DEFAULT_BASE_URLS`). Each URL
 * still goes through the operator's allowlist.
 */
export const PROVIDERS = [
  {
    value: "openai_compatible",
    label: "OpenAI-compatible",
    keyRequired: false,
    baseUrl: "",
  },
  {
    value: "anthropic",
    label: "Anthropic",
    keyRequired: true,
    baseUrl: "https://api.anthropic.com",
  },
  {
    value: "google",
    label: "Google",
    keyRequired: true,
    baseUrl: "https://generativelanguage.googleapis.com",
  },
] as const;

export type Provider = (typeof PROVIDERS)[number]["value"];

/** The provider the form opens on, and the API's default. */
export const DEFAULT_PROVIDER: Provider = "openai_compatible";

const PROVIDER_LABELS: Readonly<Record<string, string>> = Object.fromEntries(
  PROVIDERS.map((p) => [p.value, p.label]),
);

export function providerLabel(provider: string): string {
  return labelOf(PROVIDER_LABELS, provider);
}

function providerOf(provider: string) {
  return PROVIDERS.find((p) => p.value === provider) ?? null;
}

/** Whether the provider's API takes no request without a key (Anthropic, Google). */
export function providerNeedsKey(provider: string): boolean {
  return providerOf(provider)?.keyRequired === true;
}

/** The endpoint the form starts at for a provider: its vendor's, or none for an OpenAI-compatible one. */
export function providerBaseUrl(provider: string): string {
  return providerOf(provider)?.baseUrl ?? "";
}

/**
 * The base URL after the provider changed: the new provider's own endpoint
 * where the field is empty or still holds one provider's starting URL, and
 * what the member typed otherwise (it stays editable, and the operator's
 * allowlist has the last word).
 */
export function baseUrlAfterProviderChange(
  current: string,
  provider: string,
): string {
  const typed = current.trim();
  const isStart = PROVIDERS.some(
    (p) => p.baseUrl !== "" && p.baseUrl === typed,
  );
  return typed === "" || isStart ? providerBaseUrl(provider) : current;
}

/** What the base URL field says of the provider's endpoint. */
export function baseUrlHelp(provider: string): string {
  return providerOf(provider)?.keyRequired
    ? "The vendor's own API endpoint, filled in for you: change it only for a gateway the operator lists. Its host and port must be on the operator's allowlist, and it is fixed: another endpoint is another credential."
    : "Requests go to /chat/completions under it. Its host and port must be on the operator's allowlist, and it is fixed: another endpoint is another credential.";
}

const STATUS_LABELS: Readonly<Record<string, string>> = {
  active: "Active",
  revoked: "Revoked",
};

/** A credential is active, or revoked for good. */
export function credentialStatusLabel(status: string): string {
  return labelOf(STATUS_LABELS, status);
}

/** How a call that was made ended (`LlmCallOutcome`). */
const OUTCOME_LABELS: Readonly<Record<string, string>> = {
  ok: "Answered",
  invalid_output: "Answer broke its schema",
  refused: "Model declined",
  rate_limited: "Rate limited",
  auth: "Credential refused",
  timeout: "Timed out",
  error: "Provider error",
};

export function outcomeLabel(outcome: string): string {
  return labelOf(OUTCOME_LABELS, outcome);
}

/** What to do about an outcome that is not an answer. */
const OUTCOME_ADVICE: Readonly<Record<string, string>> = {
  invalid_output: "the endpoint answered, but not with the answer's schema",
  refused: "the model declined to answer the test sentence",
  rate_limited: "the provider asks to slow down; try again later",
  auth: "the provider refused the secret; revoke this credential and add one with a valid key",
  timeout: "the endpoint did not answer in time",
  error:
    "the endpoint failed, redirected or sent an answer that could not be read",
};

/** A test's result in a sentence: the outcome, the latency and the HTTP status. */
export function testResultText(
  result: Pick<LlmCredentialTestOut, "outcome" | "latency_ms" | "status_code">,
): string {
  const status =
    result.status_code === null ? "" : ` (HTTP ${result.status_code})`;
  const lead = `${outcomeLabel(result.outcome)} in ${result.latency_ms.toLocaleString("en")} ms${status}`;
  const advice = OUTCOME_ADVICE[result.outcome];
  return advice ? `${lead}: ${advice}.` : `${lead}.`;
}

/** A credential's last error (its call's code: `llm_<outcome>`, or `llm_rejected`), as the list explains it. */
const LAST_ERROR_TEXT: Readonly<Record<string, string>> = {
  llm_auth: "The provider refused the secret (401 or 403).",
  llm_rate_limited: "The provider rate limited the last call.",
  llm_timeout: "The provider did not answer the last call in time.",
  llm_invalid_output: "The model's last answer broke the answer's schema.",
  llm_refused: "The model declined to answer the last call.",
  llm_error: "The provider failed the last call.",
  llm_rejected:
    "The provider rejected the last request with a status no retry fixes (a redirect, or a 400, 404, 413, 415 or 422).",
};

/** The last call's failure, explained; "" when it answered. */
export function lastErrorText(code: string): string {
  if (!code) {
    return "";
  }
  return LAST_ERROR_TEXT[code] ?? `The last call failed (${code}).`;
}

/**
 * Why an LLM scorer's call failed a communication's scoring: the worker
 * stores the fixed code alone (ADR-0036). Null for any other failure.
 */
const FAILURE_TEXT: Readonly<Record<string, string>> = {
  llm_consent_missing:
    "No owner has consented to sending text to the LLM scorer's host: nothing was sent.",
  llm_credential_revoked:
    "The LLM scorer's credential is revoked: nothing was sent.",
  llm_daily_cap_reached:
    "The LLM scorer's credential reached its daily request cap: nothing was sent.",
  llm_host_not_allowed:
    "The operator's allowlist no longer lists the LLM scorer's endpoint: nothing was sent.",
  llm_unavailable:
    "This server cannot open LLM credentials (its credentials keys are missing or changed): nothing was sent.",
  llm_prompt_version:
    "The LLM scorer's prompt is not one this build has: nothing was sent.",
  // Internal: the job reached a worker that may not call a provider, and runs again on one that may.
  llm_wrong_queue:
    "An internal error stopped the LLM call before anything was sent; the job runs again.",
  ...LAST_ERROR_TEXT,
  // A refusal is the model's answer, not an error: it is never retried, and no other model is tried (slice 4.11).
  llm_refused:
    "The model declined to answer this text (a refusal, not an error): it is not retried and no other model was tried.",
};

export function llmFailureText(code: string): string | null {
  return Object.hasOwn(FAILURE_TEXT, code) ? FAILURE_TEXT[code] : null;
}

/** A credential's usage today: what the daily cap counts (every call, from midnight UTC). */
export function usageText(
  credential: Pick<LlmCredentialOut, "calls_today" | "daily_request_cap">,
): string {
  const calls = credential.calls_today ?? 0;
  return `${calls.toLocaleString("en")} of ${credential.daily_request_cap.toLocaleString("en")} calls today (UTC)`;
}

/** What a list shows of a secret: its first characters, never more. */
export function secretPrefixText(prefix: string): string {
  return prefix ? `${prefix}…` : "no key";
}

// ---- forms ----------------------------------------------------------------------------

/** The API's bounds on a credential (`orgs.services.llm`). */
export const LABEL_MAX = 120;
export const BASE_URL_MAX = 2048;
export const MODEL_MAX = 200;
export const SECRET_MAX = 4096;
export const CAP_DEFAULT = 200;
export const CAP_MAX = 100_000;

const MODEL_ID = /^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$/;
// A header value: printable ASCII without spaces.
const SECRET_CHARS = /^[\x21-\x7e]*$/;

/**
 * A credential's fields, the secret apart: it never enters a form's state
 * (`secretProblem` checks it when it is read, at submit).
 */
export const credentialSchema = z.object({
  label: z
    .string()
    .trim()
    .min(1, "Give the credential a label")
    .max(LABEL_MAX, `At most ${LABEL_MAX} characters`),
  provider: z.enum(["openai_compatible", "anthropic", "google"]),
  base_url: z
    .string()
    .trim()
    .min(1, "Enter the endpoint's base URL")
    .max(BASE_URL_MAX, `At most ${BASE_URL_MAX} characters`)
    .regex(
      /^https?:\/\//i,
      "Starts with https:// (http:// only where the operator allows it)",
    ),
  model: z
    .string()
    .trim()
    .min(1, "Enter the provider's model id")
    .max(MODEL_MAX, `At most ${MODEL_MAX} characters`)
    .regex(MODEL_ID, "Letters, digits and . _ : / @ + - only"),
  daily_request_cap: z.coerce
    .number({ message: "The cap is a whole number of calls" })
    .int("The cap is a whole number of calls")
    .min(1, `1 to ${CAP_MAX.toLocaleString("en")} calls a day`)
    .max(CAP_MAX, `1 to ${CAP_MAX.toLocaleString("en")} calls a day`),
});

export type CredentialValues = z.input<typeof credentialSchema>;
export type CredentialParsed = z.output<typeof credentialSchema>;

/**
 * Why a secret would be refused, in words that never repeat it; null when it
 * is fine. Anthropic and Google take no request without one.
 */
export function secretProblem(
  secret: string,
  provider: string = DEFAULT_PROVIDER,
): string | null {
  if (secret === "" && providerNeedsKey(provider)) {
    return `${providerLabel(provider)} needs a key: paste its API key.`;
  }
  if (secret.length > SECRET_MAX) {
    return `A secret is at most ${SECRET_MAX.toLocaleString("en")} characters.`;
  }
  if (!SECRET_CHARS.test(secret)) {
    return "A secret is printable characters without spaces.";
  }
  return null;
}

/** The fields a refusal may point at. */
export type CredentialField =
  | "label"
  | "base_url"
  | "model"
  | "secret"
  | "daily_request_cap";

export interface Refusal<Field extends string> {
  /** The field the refusal is about, or null for the form's notice. */
  field: Field | null;
  message: string;
}

export const HOST_NOT_ALLOWED =
  "This endpoint is not on the operator's allowlist of LLM hosts, or the operator allows it over https only. Ask the operator to list its host and port, or use an endpoint they list.";

export const LLM_UNAVAILABLE =
  "This server cannot store LLM credentials: the operator has not configured its credentials keys. Nothing was stored; ask the operator to set them up.";

const CREDENTIAL_FIELD_TEXT: Readonly<Record<CredentialField, string>> = {
  label: `A label is 1 to ${LABEL_MAX} characters.`,
  base_url: "The endpoint is not one the API accepts.",
  model: `A model id is 1 to ${MODEL_MAX} letters, digits and . _ : / @ + -.`,
  secret: "A secret is printable characters without spaces.",
  daily_request_cap: `The cap is 1 to ${CAP_MAX.toLocaleString("en")} calls a day.`,
};

/**
 * Why adding a credential was refused: every code the API documents, at its
 * field or in the form's notice, with what to do next; any other field the
 * API names in this screen's words (never the API's echo of a value), and
 * anything else in the API's own words, which never hold the secret.
 */
export function credentialRefusal(error: unknown): Refusal<CredentialField> {
  const fields = fieldMessages(error);
  if (fields.secret === "is required") {
    // Anthropic and Google (422 on `secret`): the form checks it first.
    return {
      field: "secret",
      message: "This provider needs a key: paste its API key.",
    };
  }
  switch (problemCode(error)) {
    case "host_not_allowed":
      return { field: "base_url", message: HOST_NOT_ALLOWED };
    case "endpoint_invalid":
      return {
        field: "base_url",
        message: `The endpoint breaks a rule of LLM endpoints: ${fields.base_url ?? problemMessage(error)}`,
      };
    case "llm_unavailable":
      return { field: null, message: LLM_UNAVAILABLE };
    case "credential_label_taken":
      return {
        field: "label",
        message:
          "Another credential of your organization has this label: choose another.",
      };
    default:
      break;
  }
  const field = (Object.keys(CREDENTIAL_FIELD_TEXT) as CredentialField[]).find(
    (name) => fields[name] !== undefined,
  );
  if (field) {
    return { field, message: CREDENTIAL_FIELD_TEXT[field] };
  }
  return { field: null, message: problemMessage(error) };
}

/** Why a credential's test was refused before anything was sent. */
export function testRefusal(error: unknown): string {
  switch (problemCode(error)) {
    case "credential_revoked":
      return "This credential is revoked: nothing was sent. Add a new credential to use the endpoint again.";
    case "llm_daily_cap_reached":
      return "This credential reached its daily request cap: nothing was sent. The count starts again at midnight UTC.";
    case "host_not_allowed":
      return "The operator's allowlist no longer lists this credential's endpoint: nothing was sent.";
    case "llm_unavailable":
      return "This server cannot open the credential's secret (its credentials keys are missing or changed): nothing was sent. Ask the operator.";
    case "not_found":
      return "This credential is not one of your organization's.";
    default:
      return problemMessage(error);
  }
}

/** Why revoking a credential was refused. */
export function revokeRefusal(error: unknown): string {
  return problemCode(error) === "not_found"
    ? "This credential is not one of your organization's."
    : problemMessage(error);
}

// ---- consent --------------------------------------------------------------------------

/*
 * The statement an owner consents to is the API's (`egress_consents_list`
 * answers it with its version), shown as it is written: what is sent, what
 * masking does and does not catch, the provider's retention and what a
 * gateway host means. A consent stands only under the current statement
 * (`stands`); one given to an older statement asks for consent again.
 */

/** What the dialog adds to the statement: what revoking does. */
export const CONSENT_REVOKES =
  "Revoking consent stops calls to this host at once: the worker checks consent before every call, and a refused call sends nothing.";

/** Whether the typed slug is the organization's: the grant button waits for it. */
export function slugMatches(typed: string, slug: string): boolean {
  return typed.trim() === slug;
}

/** The newest consent row of `host`, or null when it never had one. */
export function consentFor(
  consents: readonly EgressConsentOut[],
  host: string,
): EgressConsentOut | null {
  return consents.find((consent) => consent.host === host) ?? null;
}

/**
 * The hosts a consent can be about: each credential's (active first) and
 * each host with a consent row, once each.
 */
export function consentHosts(
  credentials: readonly Pick<LlmCredentialOut, "host" | "status">[],
  consents: readonly Pick<EgressConsentOut, "host">[],
): string[] {
  const active = credentials.filter((c) => c.status === "active");
  const rest = credentials.filter((c) => c.status !== "active");
  return [...new Set([...active, ...rest, ...consents].map((row) => row.host))];
}

/**
 * The provider a grant for `host` is recorded under (the API keeps it on the
 * consent row): the one an active credential of the host names, else any
 * credential's, else the host's last consent row's, else the default.
 */
export function providerOfHost(
  credentials: readonly Pick<
    LlmCredentialOut,
    "host" | "status" | "provider"
  >[],
  consents: readonly Pick<EgressConsentOut, "host" | "provider">[],
  host: string,
): string {
  const named = credentials.filter((c) => c.host === host);
  return (
    named.find((c) => c.status === "active")?.provider ??
    named[0]?.provider ??
    consents.find((c) => c.host === host)?.provider ??
    DEFAULT_PROVIDER
  );
}

/** Whether a host's consent counts: granted, under the current statement. */
export function consentStands(
  consent: Pick<EgressConsentOut, "granted" | "stands"> | null,
): boolean {
  return consent?.granted === true && consent.stands === true;
}

/** A consent granted under an earlier statement: the owner must consent again. */
export function consentOutdated(
  consent: Pick<EgressConsentOut, "granted" | "stands"> | null,
): boolean {
  return consent?.granted === true && consent.stands !== true;
}

/** A host's consent state, in a few words. */
export function consentStateText(consent: EgressConsentOut | null): string {
  if (!consent) {
    return "No consent";
  }
  if (consentOutdated(consent)) {
    return "Needs consent again (the statement changed)";
  }
  return consent.granted ? "Granted" : "Revoked";
}

/** The row's state for screens and tests: granted, outdated or none. */
export function consentState(
  consent: EgressConsentOut | null,
): "granted" | "outdated" | "not-granted" {
  if (consentStands(consent)) {
    return "granted";
  }
  return consentOutdated(consent) ? "outdated" : "not-granted";
}

/** Who granted or revoked a host's consent, and when. */
export function consentByline(consent: EgressConsentOut): string {
  const who = consent.actor.display_name || consent.actor.email;
  const what = consent.granted ? "Granted" : "Revoked";
  return `${what} by ${who}, ${formatDate(consent.created_at)} · statement v${consent.statement_version}`;
}

/** Why a grant or a revocation was refused. */
export function consentRefusal(error: unknown): Refusal<"slug"> {
  switch (problemCode(error)) {
    case "slug_mismatch":
      return {
        field: "slug",
        message:
          "That is not your organization's slug: type it exactly to consent.",
      };
    case "host_not_allowed":
      return {
        field: null,
        message:
          "The operator's allowlist does not list this host: consent is given only for a host the operator allows.",
      };
    case "endpoint_invalid":
      return {
        field: null,
        message: "This is not a host and port the API accepts.",
      };
    default:
      return { field: null, message: problemMessage(error) };
  }
}

// ---- LLM scorers ----------------------------------------------------------------------

/** The registry's bounds on a name and a version (`modelregistry.services.candidates`). */
export const SCORER_NAME_MAX = 64;
export const SCORER_VERSION_MAX = 100;
export const SCORER_LABEL_MAX = 120;
export const SCORER_DESCRIPTION_MAX = 2000;

export const scorerSchema = z.object({
  name: z
    .string()
    .trim()
    .min(1, "Give the scorer a name")
    .max(SCORER_NAME_MAX, `At most ${SCORER_NAME_MAX} characters`)
    .regex(
      /^[a-z0-9]+(?:-[a-z0-9]+)*$/,
      "Lowercase letters and digits joined by hyphens",
    ),
  version: z
    .string()
    .trim()
    .min(1, "Give it a version")
    .max(SCORER_VERSION_MAX, `At most ${SCORER_VERSION_MAX} characters`)
    .regex(
      /^[A-Za-z0-9][A-Za-z0-9._+-]*$/,
      "Letters, digits, dots, hyphens, pluses and underscores",
    ),
  label: z
    .string()
    .trim()
    .max(SCORER_LABEL_MAX, `At most ${SCORER_LABEL_MAX} characters`),
  description: z
    .string()
    .trim()
    .max(
      SCORER_DESCRIPTION_MAX,
      `At most ${SCORER_DESCRIPTION_MAX} characters`,
    ),
});

export type ScorerValues = z.input<typeof scorerSchema>;
export type ScorerParsed = z.output<typeof scorerSchema>;

export type ScorerField = "name" | "version" | "label" | "description";

const SCORER_FIELD_TEXT: Readonly<Record<ScorerField, string>> = {
  name: `A name is lowercase letters and digits joined by hyphens, at most ${SCORER_NAME_MAX} characters, and not a built-in model's.`,
  version: `A version is letters, digits, dots, hyphens, pluses and underscores, at most ${SCORER_VERSION_MAX} characters.`,
  label: `A label is at most ${SCORER_LABEL_MAX} characters.`,
  description: `A description is at most ${SCORER_DESCRIPTION_MAX} characters.`,
};

/** Why registering an LLM scorer was refused, with what to do next. */
export function scorerRefusal(error: unknown): Refusal<ScorerField> {
  const fields = fieldMessages(error);
  switch (problemCode(error)) {
    case "consent_missing":
      return {
        field: null,
        message:
          "No owner has consented to sending text to this credential's host. An owner grants consent under Consents on this page; then register the scorer.",
      };
    case "credential_revoked":
      return {
        field: null,
        message:
          "This credential is revoked: add a new one to register a scorer with its endpoint.",
      };
    case "model_version_taken":
      return {
        field: "version",
        message:
          "Your organization already has a model with this name and version: choose another version.",
      };
    default:
      break;
  }
  if (fields.credential_id) {
    return {
      field: null,
      message: "This credential is not one of your organization's.",
    };
  }
  const field = (Object.keys(SCORER_FIELD_TEXT) as ScorerField[]).find(
    (name) => fields[name] !== undefined,
  );
  if (field) {
    return { field, message: SCORER_FIELD_TEXT[field] };
  }
  return { field: null, message: problemMessage(error) };
}
