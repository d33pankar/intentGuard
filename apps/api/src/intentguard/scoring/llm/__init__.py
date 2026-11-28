"""LLM scorers (ADR-0036), framework-free: the versioned prompt and its delimiters
(`prompt`), the answer's schema (`schema`), grounding of quotes (`grounding`), what every
adapter shares (`exchange`: the `Exchange`, the outcomes, the bounds, the one deadline), the
three adapters (`openai_compatible` by hand over httpx; `anthropic` and `google`, slice 4.11,
over the vendors' official SDKs, held to the same bounds by `sdk`), which of them a credential
reaches (`providers`), a provider's batch interface (`batch`), the errors a call ends with
(`errors`), and the scorer the pipeline runs (`scorer`). The one way out to a provider is
`communications.services.llm`, which checks consent, the credential, the allowlist and the
cap before any byte leaves."""
