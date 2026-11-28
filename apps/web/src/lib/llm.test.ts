import { describe, expect, it } from "vitest";
import { consent, credential, HOST, refusal } from "@/test/llm";
import {
  baseUrlAfterProviderChange,
  baseUrlHelp,
  CONSENT_REVOKES,
  consentByline,
  consentFor,
  consentHosts,
  consentOutdated,
  consentRefusal,
  consentStands,
  consentState,
  consentStateText,
  credentialRefusal,
  credentialSchema,
  HOST_NOT_ALLOWED,
  LLM_UNAVAILABLE,
  lastErrorText,
  llmFailureText,
  outcomeLabel,
  PROVIDERS,
  providerBaseUrl,
  providerLabel,
  providerNeedsKey,
  providerOfHost,
  revokeRefusal,
  scorerRefusal,
  scorerSchema,
  secretPrefixText,
  secretProblem,
  slugMatches,
  testRefusal,
  testResultText,
  usageText,
} from "./llm";

describe("the LLM providers' vocabulary", () => {
  it("names the provider and every outcome a call ends with", () => {
    expect(providerLabel("openai_compatible")).toBe("OpenAI-compatible");
    expect(providerLabel("anthropic")).toBe("Anthropic");
    expect(
      [
        "ok",
        "invalid_output",
        "refused",
        "rate_limited",
        "auth",
        "timeout",
        "error",
      ].map(outcomeLabel),
    ).toEqual([
      "Answered",
      "Answer broke its schema",
      "Model declined",
      "Rate limited",
      "Credential refused",
      "Timed out",
      "Provider error",
    ]);
  });

  it("says a test's outcome, its latency and the HTTP status, with advice when it failed", () => {
    expect(
      testResultText({ outcome: "ok", latency_ms: 1234, status_code: 200 }),
    ).toBe("Answered in 1,234 ms (HTTP 200).");
    expect(
      testResultText({ outcome: "auth", latency_ms: 40, status_code: 401 }),
    ).toBe(
      "Credential refused in 40 ms (HTTP 401): the provider refused the secret; revoke this credential and add one with a valid key.",
    );
    expect(
      testResultText({
        outcome: "timeout",
        latency_ms: 60000,
        status_code: null,
      }),
    ).toBe("Timed out in 60,000 ms: the endpoint did not answer in time.");
  });

  it("shows today's calls against the cap, and a secret's prefix only", () => {
    expect(
      usageText(credential({ calls_today: 12, daily_request_cap: 2000 })),
    ).toBe("12 of 2,000 calls today (UTC)");
    expect(secretPrefixText("sk-a")).toBe("sk-a…");
    expect(secretPrefixText("")).toBe("no key");
  });

  it("explains a credential's last error, and nothing when it answered", () => {
    expect(lastErrorText("")).toBe("");
    expect(lastErrorText("llm_auth")).toBe(
      "The provider refused the secret (401 or 403).",
    );
    expect(lastErrorText("llm_future")).toBe(
      "The last call failed (llm_future).",
    );
  });

  it.each([
    ["llm_consent_missing", /No owner has consented/],
    ["llm_credential_revoked", /credential is revoked/],
    ["llm_daily_cap_reached", /daily request cap/],
    ["llm_host_not_allowed", /allowlist no longer lists/],
    ["llm_unavailable", /credentials keys/],
    ["llm_prompt_version", /prompt is not one this build has/],
    ["llm_timeout", /did not answer/],
    ["llm_rejected", /rejected the last request with a status no retry fixes/],
    [
      "llm_wrong_queue",
      /An internal error stopped the LLM call before anything was sent/,
    ],
  ])("words a scoring failure stored as %s", (code, text) => {
    expect(llmFailureText(code)).toMatch(text);
  });

  it("leaves any other scoring failure as it is", () => {
    expect(llmFailureText("ScorerError: The model failed")).toBeNull();
    expect(llmFailureText("")).toBeNull();
    expect(llmFailureText("constructor")).toBeNull();
  });
});

describe("the providers a credential may name (slice 4.11)", () => {
  it("names OpenAI-compatible, Anthropic and Google, the two vendors needing a key", () => {
    expect(PROVIDERS.map((p) => [p.value, p.label])).toEqual([
      ["openai_compatible", "OpenAI-compatible"],
      ["anthropic", "Anthropic"],
      ["google", "Google"],
    ]);
    expect(providerLabel("google")).toBe("Google");
    expect(providerNeedsKey("openai_compatible")).toBe(false);
    expect(providerNeedsKey("anthropic")).toBe(true);
    expect(providerNeedsKey("google")).toBe(true);
    expect(providerNeedsKey("future")).toBe(false);
  });

  it("starts the form at the vendor's endpoint, and at none for an OpenAI-compatible one", () => {
    expect(providerBaseUrl("anthropic")).toBe("https://api.anthropic.com");
    expect(providerBaseUrl("google")).toBe(
      "https://generativelanguage.googleapis.com",
    );
    expect(providerBaseUrl("openai_compatible")).toBe("");
    expect(providerBaseUrl("future")).toBe("");
  });

  it("changes the endpoint only where it is empty or one provider's own", () => {
    expect(baseUrlAfterProviderChange("", "anthropic")).toBe(
      "https://api.anthropic.com",
    );
    expect(baseUrlAfterProviderChange("  ", "google")).toBe(
      "https://generativelanguage.googleapis.com",
    );
    expect(
      baseUrlAfterProviderChange("https://api.anthropic.com", "google"),
    ).toBe("https://generativelanguage.googleapis.com");
    expect(
      baseUrlAfterProviderChange(
        "https://api.anthropic.com",
        "openai_compatible",
      ),
    ).toBe("");
    // What the member typed stays.
    expect(
      baseUrlAfterProviderChange("http://llm-stub:8090/v1", "anthropic"),
    ).toBe("http://llm-stub:8090/v1");
    expect(baseUrlHelp("anthropic")).toMatch(/vendor's own API endpoint/);
    expect(baseUrlHelp("openai_compatible")).toMatch(/\/chat\/completions/);
  });

  it("requires a key for Anthropic and Google, and words it without a secret", () => {
    expect(secretProblem("", "anthropic")).toBe(
      "Anthropic needs a key: paste its API key.",
    );
    expect(secretProblem("", "google")).toBe(
      "Google needs a key: paste its API key.",
    );
    expect(secretProblem("", "openai_compatible")).toBeNull();
    expect(secretProblem("")).toBeNull();
    expect(secretProblem("sk-ok", "anthropic")).toBeNull();
    // The other rules still hold for every provider.
    expect(secretProblem("two words", "anthropic")).toMatch(/printable/);
  });

  it("words the API's required-secret refusal at the field", () => {
    expect(
      credentialRefusal(
        refusal("invalid_input", [{ field: "secret", message: "is required" }]),
      ),
    ).toEqual({
      field: "secret",
      message: "This provider needs a key: paste its API key.",
    });
  });

  it("records a grant under the provider the host's credentials name, an active one first", () => {
    const credentials = [
      credential({ id: "k1", provider: "google", status: "revoked" }),
      credential({ id: "k2", provider: "anthropic" }),
    ];
    expect(providerOfHost(credentials, [], HOST)).toBe("anthropic");
    expect(providerOfHost([credentials[0]], [], HOST)).toBe("google");
    expect(providerOfHost([], [consent({ provider: "google" })], HOST)).toBe(
      "google",
    );
    expect(providerOfHost([], [], HOST)).toBe("openai_compatible");
    expect(providerOfHost(credentials, [], "other:443")).toBe(
      "openai_compatible",
    );
  });

  it("says a refusal is not an error, and is not retried", () => {
    expect(llmFailureText("llm_refused")).toMatch(
      /declined to answer this text.*not retried and no other model was tried/,
    );
    // A credential's last error keeps its own words.
    expect(lastErrorText("llm_refused")).toBe(
      "The model declined to answer the last call.",
    );
  });
});

describe("a credential's form", () => {
  const valid = {
    label: "Stub",
    provider: "openai_compatible",
    base_url: "http://llm-stub:8090/v1",
    model: "stub-model",
    daily_request_cap: "200",
  };

  it("takes the API's bounds, the secret apart", () => {
    expect(credentialSchema.parse(valid)).toEqual({
      ...valid,
      daily_request_cap: 200,
    });
    expect(
      credentialSchema.safeParse({ ...valid, base_url: "ftp://x" }).success,
    ).toBe(false);
    expect(
      credentialSchema.safeParse({ ...valid, model: "two words" }).success,
    ).toBe(false);
    expect(
      credentialSchema.safeParse({ ...valid, daily_request_cap: "0" }).success,
    ).toBe(false);
    expect(Object.keys(credentialSchema.shape)).not.toContain("secret");
  });

  it("checks a secret in words that never repeat it", () => {
    expect(secretProblem("")).toBeNull();
    expect(secretProblem("sk-abc123")).toBeNull();
    const spaced = "sk-with space";
    expect(secretProblem(spaced)).toBe(
      "A secret is printable characters without spaces.",
    );
    expect(secretProblem(spaced)).not.toContain(spaced);
    expect(secretProblem("x".repeat(4097))).toBe(
      "A secret is at most 4,096 characters.",
    );
  });

  it.each([
    [
      "host_not_allowed",
      [{ field: "base_url", message: "is not listed" }],
      { field: "base_url", message: HOST_NOT_ALLOWED },
    ],
    [
      "endpoint_invalid",
      [{ field: "base_url", message: "The endpoint's URL holds no user info" }],
      {
        field: "base_url",
        message:
          "The endpoint breaks a rule of LLM endpoints: The endpoint's URL holds no user info",
      },
    ],
    ["llm_unavailable", [], { field: null, message: LLM_UNAVAILABLE }],
    [
      "credential_label_taken",
      [{ field: "label", message: "is taken" }],
      {
        field: "label",
        message:
          "Another credential of your organization has this label: choose another.",
      },
    ],
    [
      "invalid_input",
      [
        {
          field: "body.payload.secret",
          message: "at most 4096 printable characters",
        },
      ],
      {
        field: "secret",
        message: "A secret is printable characters without spaces.",
      },
    ],
    [
      "invalid_input",
      [{ field: "daily_request_cap", message: "1 to 100000" }],
      {
        field: "daily_request_cap",
        message: "The cap is 1 to 100,000 calls a day.",
      },
    ],
    [
      "invalid_input",
      [{ field: "model", message: "1 to 200 characters" }],
      {
        field: "model",
        message: "A model id is 1 to 200 letters, digits and . _ : / @ + -.",
      },
    ],
  ] as const)("words a %s refusal at its place", (code, fields, expected) => {
    expect(credentialRefusal(refusal(code, [...fields]))).toEqual(expected);
  });

  it("names the operator's allowlist without listing it", () => {
    expect(HOST_NOT_ALLOWED).toMatch(/operator's allowlist/);
    expect(HOST_NOT_ALLOWED).not.toMatch(/:\d+/);
  });

  it("gives anything else in the API's words", () => {
    expect(credentialRefusal(refusal("rate_limited", [], "Slow down"))).toEqual(
      {
        field: null,
        message: "Slow down",
      },
    );
  });
});

describe("a credential's test and revocation", () => {
  it.each([
    ["credential_revoked", /revoked: nothing was sent/],
    [
      "llm_daily_cap_reached",
      /daily request cap: nothing was sent.*midnight UTC/,
    ],
    ["host_not_allowed", /allowlist no longer lists/],
    ["llm_unavailable", /cannot open the credential's secret/],
    ["not_found", /not one of your organization's/],
  ])("words a test refused as %s", (code, text) => {
    expect(testRefusal(refusal(code))).toMatch(text);
  });

  it("gives any other refusal in the API's words", () => {
    expect(testRefusal(refusal("rate_limited", [], "Slow down"))).toBe(
      "Slow down",
    );
    expect(revokeRefusal(refusal("not_found"))).toMatch(
      /not one of your organization's/,
    );
    expect(revokeRefusal(refusal("rate_limited", [], "Slow down"))).toBe(
      "Slow down",
    );
  });
});

describe("consent", () => {
  it("adds to the API's statement only what revoking does", () => {
    expect(CONSENT_REVOKES).toMatch(
      /^Revoking consent stops calls to this host at once/,
    );
  });

  it("checks the typed slug exactly, spaces around it aside", () => {
    expect(slugMatches(" lab ", "lab")).toBe(true);
    expect(slugMatches("Lab", "lab")).toBe(false);
    expect(slugMatches("", "lab")).toBe(false);
  });

  it("reads each host's state and who set it", () => {
    const granted = consent();
    const revoked = consent({
      host: "api.example.com:443",
      action: "revoked",
      granted: false,
      actor: {
        id: "u2",
        email: "o2@lab.test",
        display_name: "Asha",
        is_staff: false,
      },
    });
    expect(consentFor([granted, revoked], HOST)).toBe(granted);
    expect(consentFor([granted], "other:1")).toBeNull();
    expect(consentStateText(granted)).toBe("Granted");
    expect(consentStateText(revoked)).toBe("Revoked");
    expect(consentStateText(null)).toBe("No consent");
    expect(consentByline(granted)).toMatch(
      /^Granted by owner@lab\.test, .* · statement v4$/,
    );
    expect(consentByline(revoked)).toMatch(/^Revoked by Asha, /);
  });

  it("asks for consent again when a grant was given to an earlier statement", () => {
    // Given under version 3: version 4 says what a provider keeps of a batch.
    const outdated = consent({ stands: false, statement_version: 3 });
    expect(consentStands(outdated)).toBe(false);
    expect(consentOutdated(outdated)).toBe(true);
    expect(consentStateText(outdated)).toBe(
      "Needs consent again (the statement changed)",
    );
    expect(consentState(outdated)).toBe("outdated");
    expect(consentState(consent())).toBe("granted");
    expect(consentState(null)).toBe("not-granted");
    // A revocation is a revocation, whichever statement it was under.
    const revoked = consent({
      granted: false,
      action: "revoked",
      stands: false,
    });
    expect(consentOutdated(revoked)).toBe(false);
    expect(consentState(revoked)).toBe("not-granted");
  });

  it("lists every host once: the active credentials' first, then the rest and the consents'", () => {
    expect(
      consentHosts(
        [
          credential({ host: "old:1", status: "revoked" }),
          credential({ host: HOST }),
          credential({ id: "k2", host: HOST }),
        ],
        [consent({ host: "gone:2" }), consent()],
      ),
    ).toEqual([HOST, "old:1", "gone:2"]);
  });

  it.each([
    ["slug_mismatch", "slug", /not your organization's slug/],
    ["host_not_allowed", null, /allowlist does not list this host/],
    ["endpoint_invalid", null, /not a host and port/],
  ] as const)("words a consent refused as %s", (code, field, text) => {
    const words = consentRefusal(refusal(code));
    expect(words.field).toBe(field);
    expect(words.message).toMatch(text);
  });
});

describe("an LLM scorer", () => {
  it("takes the registry's name and version rules", () => {
    const valid = {
      name: "acme-llm",
      version: "v1",
      label: "",
      description: "",
    };
    expect(scorerSchema.parse(valid)).toEqual(valid);
    expect(scorerSchema.safeParse({ ...valid, name: "Acme LLM" }).success).toBe(
      false,
    );
    expect(scorerSchema.safeParse({ ...valid, version: "-1" }).success).toBe(
      false,
    );
  });

  it.each([
    [
      "consent_missing",
      [],
      null,
      /No owner has consented to sending text to this credential's host/,
    ],
    ["credential_revoked", [], null, /credential is revoked/],
    [
      "model_version_taken",
      [],
      "version",
      /already has a model with this name and version/,
    ],
    [
      "invalid_input",
      [{ field: "credential_id", message: "is not one of the organization's" }],
      null,
      /not one of your organization's/,
    ],
    [
      "invalid_input",
      [{ field: "name", message: "is a built-in model's name" }],
      "name",
      /not a built-in model's/,
    ],
  ] as const)("words a registration refused as %s", (code, fields, field, text) => {
    const words = scorerRefusal(refusal(code, [...fields]));
    expect(words.field).toBe(field);
    expect(words.message).toMatch(text);
  });
});
