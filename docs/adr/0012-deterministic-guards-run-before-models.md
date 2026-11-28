# ADR-0012: Deterministic guards run before models, opt-out first

Status: accepted · Date: 2026-10-30

## Context
The prototype applied two deterministic rules inside each scorer: a bare
yes/no reply abstains, and an explicit opt-out decides "Not interested". It
ran the bare-reply check first, so short opt-outs such as "Unsubscribe me."
or "DNC" abstained instead of stopping, and every scorer re-implemented the
rules with slightly different scores (0.05 vs `min(p, 0.15)`).

## Decision
The scoring pipeline (`intentguard.scoring.pipeline.assess`) owns the guards
and runs them in this order, before any model:

1. explicit opt-out (`domain.signals.opt_out_detected`): label `DISENGAGED`,
   score `min(model score, 0.15)`, `opt_out_detected=True`, guard `opt_out`;
2. bare reply (`domain.signals.bare_response_detected`): label `UNCERTAIN`,
   score `0.5`, `insufficient_signal=True`, guard `bare_reply`, the model is
   not called.

Scorers return only a score and their own evidence parts; the policy band
of the campaign's current policy version turns the score into a label. Text
is normalized first (NFKC, ASCII quotes and dashes), so typographic
apostrophes cannot defeat a rule.

## Consequences
Every model, including future LLM scorers, is judged by the same rules and
the same policy; benchmark runs and production rows are comparable. The
assessment records which guard fired, so dashboards never infer it from
evidence text.
