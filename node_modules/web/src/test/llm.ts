import type {
  EgressConsentOut,
  LlmCredentialOut,
  LlmEvidence,
} from "@intentguard/api-client";

/*
 * Fixtures for the LLM providers' screens (ADR-0036): a credential as
 * `llm_credentials_list` answers it, a host's consent row, and an LLM
 * scorer's evidence. Every secret here is invented.
 */

export const HOST = "llm-stub:8090";

/** The consent statement's current version (slice 4.11: what a provider keeps of a batch). */
export const CURRENT_STATEMENT_VERSION = 4;

export function credential(
  fields: Partial<LlmCredentialOut> = {},
): LlmCredentialOut {
  return {
    id: "k1",
    label: "Stub provider",
    provider: "openai_compatible",
    base_url: `http://${HOST}/v1`,
    host: HOST,
    model: "stub-model",
    secret_prefix: "stub",
    status: "active",
    daily_request_cap: 200,
    calls_today: 3,
    consent_granted: true,
    created_at: "2026-11-23T10:00:00Z",
    revoked_at: null,
    last_used_at: "2026-11-23T11:00:00Z",
    last_error_code: "",
    ...fields,
  };
}

export function consent(
  fields: Partial<EgressConsentOut> = {},
): EgressConsentOut {
  return {
    id: "g1",
    host: HOST,
    provider: "openai_compatible",
    action: "granted",
    granted: true,
    // Granted under the current statement (version 4): it counts.
    stands: true,
    statement_version: CURRENT_STATEMENT_VERSION,
    actor: {
      id: "u1",
      email: "owner@lab.test",
      display_name: "",
      is_staff: false,
    },
    created_at: "2026-11-23T10:30:00Z",
    ...fields,
  };
}

export function llmEvidence(fields: Partial<LlmEvidence> = {}): LlmEvidence {
  return {
    provider: "openai_compatible",
    provider_model: "stub-model",
    prompt_version: "wts-llm-1",
    label: "INTERESTED",
    p_interested: 0.8,
    p_uncertain: 0.15,
    p_disengaged: 0.05,
    grounded: true,
    quote_count: 1,
    dropped_quotes: 0,
    truncated: false,
    rationale: "The stub read the customer as interested.",
    quotes: ["Yes please, send me the details."],
    ...fields,
  };
}

/** An API refusal as the generated client throws it. */
/** The consent statement as `egress_consents_list` answers it (an excerpt of version 4). */
export const STATEMENT =
  "For each communication an LLM scorer judges, the customer's turns are sent to this host. Masking before they leave is best-effort, not a guarantee. Not detected, and sent as spoken: names, addresses and any other identifier. The provider's own terms and retention apply to what it receives. A past period scored in bulk through a provider's batch interface is held by the provider until its batch ends, and the provider keeps the batch's results for its own retention period. At a gateway host, the model id each credential names decides which company processes the text.";

export function refusal(
  code: string,
  fields: { field: string; message: string }[] = [],
  detail: string | null = null,
) {
  return {
    success: false,
    error: { code, title: `${code} title`, detail, fields },
  };
}
