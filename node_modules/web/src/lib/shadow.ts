import type {
  DecisionChangeOut,
  ModelVersionOut,
  RateOut,
  ShadowRuleOut,
} from "@intentguard/api-client";
import { z } from "zod";
import { problemCode, problemMessage } from "@/lib/api/errors";
import { labelOf } from "@/lib/format";
import { modelHref } from "@/lib/models";
import { REVIEW_LABEL_NAMES } from "@/lib/reviews";

/*
 * Shadow scoring as the screens read it (ADR-0032): a campaign's shadow
 * rules, which have another model version score a sample of its calls
 * beside the one that decides, and the comparison of that model with the
 * deciding one. A shadow assessment never decides anything. The API is the
 * authority (`domain/shadow.py`); these mirror its bounds.
 */

/** At most this many enabled shadow rules per campaign (`SHADOW_LIMIT`). */
export const SHADOW_LIMIT = 3;

/** A rule samples this share of a campaign's calls, in whole percent. */
export const SAMPLE_MIN = 1;
export const SAMPLE_MAX = 100;

/**
 * The versions a rule may shadow: a candidate or an active one, never a
 * disabled one; candidates first, the reason a shadow exists.
 */
export function shadowableModels<
  T extends Pick<ModelVersionOut, "status" | "name" | "version">,
>(models: readonly T[]): T[] {
  const rank = (model: T) => (model.status === "candidate" ? 0 : 1);
  return models
    .filter(
      (model) => model.status === "candidate" || model.status === "active",
    )
    .sort(
      (a, b) =>
        rank(a) - rank(b) ||
        a.name.localeCompare(b.name) ||
        a.version.localeCompare(b.version),
    );
}

/** The call a Shadow card is about: when it was scored, and which version and style decided it. */
export interface ShadowedCall {
  /** When the call was scored; null while it is not. */
  scoredAt: string | null;
  /** The deciding assessment's version and style; null before there is one. */
  decidedBy: { modelId: string; promptStyle: string } | null;
}

/**
 * How many shadow rows a call may get (ADR-0032): one per model and prompt
 * style of the campaign's rules that can write one for it. A rule counts
 * when it is enabled, its model not disabled, it started before the call
 * was scored, and it is not the version and style that decided the call. A
 * rule that samples the call out writes none, so this is at most what
 * comes.
 */
export function expectedShadows(
  rules: readonly Pick<
    ShadowRuleOut,
    "enabled" | "model_status" | "model_version" | "prompt_style" | "created_at"
  >[],
  { scoredAt, decidedBy }: ShadowedCall,
): number {
  const scored = scoredAt === null ? null : Date.parse(scoredAt);
  return new Set(
    rules
      .filter((rule) => rule.enabled && rule.model_status !== "disabled")
      .filter(
        (rule) =>
          scored === null ||
          Number.isNaN(scored) ||
          Date.parse(rule.created_at) < scored,
      )
      .filter(
        (rule) =>
          decidedBy === null ||
          rule.model_version.id !== decidedBy.modelId ||
          rule.prompt_style !== decidedBy.promptStyle,
      )
      .map((rule) => `${rule.model_version.id}:${rule.prompt_style}`),
  ).size;
}

/**
 * What a Shadow card with no row says: whether the campaign shadows any
 * model, how many of its rules may score this call, and, once the card no
 * longer waits, that the call was sampled out or is not scored yet.
 */
export function shadowEmptyText({
  enabledRules,
  expected,
  following,
}: {
  /** The campaign's enabled rules. */
  enabledRules: number;
  /** Those that can write a row for this call (`expectedShadows`). */
  expected: number;
  /** Whether the card is reading the rows again. */
  following: boolean;
}): string {
  if (enabledRules === 0) {
    return "No shadow model has scored this call: the campaign shadows no model.";
  }
  if (expected === 0) {
    return "No shadow model has scored this call: the campaign's shadow rules started after it was scored, or shadow the model that decided it.";
  }
  const rules = expected === 1 ? "1 shadow rule" : `${expected} shadow rules`;
  return following
    ? `${rules} of this campaign may score this call; their rows come after the decision.`
    : `No row yet from the campaign's ${rules}: this call was sampled out, or is not yet scored.`;
}

/** A rule as a control names it: its model, and its prompt style when it has one. */
export function shadowRuleName(
  rule: Pick<ShadowRuleOut, "model_version" | "prompt_style">,
): string {
  const name = `${rule.model_version.name} ${rule.model_version.version}`;
  return rule.prompt_style ? `${name}, ${rule.prompt_style} style` : name;
}

/** A prompt style as a rule or a comparison names it: '' for a model that takes none. */
export function promptStyleText(style: string): string {
  return style === "" ? "—" : style;
}

export const shadowRuleSchema = z.object({
  model_version_id: z.string().min(1, "Choose a model to shadow"),
  // Blank: the model's own default style (and the only choice for a model that takes none).
  prompt_style: z.string().default(""),
  sample_percent: z.coerce
    .number({ message: "The sample is a whole percentage" })
    .int("The sample is a whole percentage")
    .min(SAMPLE_MIN, `The sample is ${SAMPLE_MIN} to ${SAMPLE_MAX} percent`)
    .max(SAMPLE_MAX, `The sample is ${SAMPLE_MIN} to ${SAMPLE_MAX} percent`),
});

export type ShadowRuleValues = z.input<typeof shadowRuleSchema>;
export type ShadowRuleParsed = z.output<typeof shadowRuleSchema>;

/**
 * Why starting a shadow rule was refused, for the refusals a form field
 * does not explain: each 409 the API documents, with what to do next, and
 * anything else in the API's own words.
 */
export function shadowRefusal(error: unknown): string {
  switch (problemCode(error)) {
    case "shadow_limit":
      return `This campaign already shadows ${SHADOW_LIMIT} models, the most it may: stop one of them first. The list shows them now.`;
    case "shadow_rule_exists":
      return "This model already shadows the campaign in that prompt style: the list shows its rule. Stop it first, or choose another style.";
    case "consent_missing":
      // An LLM scorer whose host has no owner's consent (ADR-0036).
      return "This LLM scorer sends text to a host no owner has consented to: an owner grants consent in Settings, LLM providers, then it may shadow the campaign.";
    default:
      return problemMessage(error);
  }
}

/**
 * What a 422 on the chosen model means: it was disabled since the models
 * were read, or it is none the organization may read. The API says no more
 * (ADR-0032), and the models are read again.
 */
export const MODEL_NOT_SHADOWABLE =
  "This model cannot be shadowed: an operator disabled it since the list was read, or it is not one your organization may read. The models are read again; choose another.";

/** The model page's tabs. */
export const MODEL_TABS = ["overview", "comparison"] as const;

export type ModelTab = (typeof MODEL_TABS)[number];

/** The tab a link asks for (`?tab=comparison`), else the overview. */
export function modelTab(value: string | string[] | undefined): ModelTab {
  const first = Array.isArray(value) ? value[0] : value;
  return MODEL_TABS.find((tab) => tab === first) ?? "overview";
}

/** A search parameter's first value, trimmed; '' when there is none. */
export function searchParam(value: string | string[] | undefined): string {
  const first = Array.isArray(value) ? value[0] : value;
  return first?.trim() ?? "";
}

/**
 * The model's comparison with the deciding model on a campaign, in a
 * prompt style ('' for the model's own default).
 */
export function comparisonHref(
  modelId: string,
  { campaignId, style = "" }: { campaignId: string; style?: string },
): string {
  const query = new URLSearchParams({
    tab: "comparison",
    campaign: campaignId,
  });
  if (style) {
    query.set("style", style);
  }
  return `${modelHref(modelId)}?${query.toString()}`;
}

/** Who labelled the calls the "against people" figures read, in the API's order. */
const LABEL_SOURCES: Readonly<Record<string, string>> = {
  annotation: "Annotations",
  review: "Reviews",
  override: "Overrides",
};

/** A label source in words: annotations, reviews, overrides. */
export function labelSourceName(source: string): string {
  return labelOf(LABEL_SOURCES, source);
}

const LABEL_SOURCE_NOTES: Readonly<Record<string, string>> = {
  annotation: "Two people, blind to both models.",
  review: "Calls the deciding model sent to review, labelled by the reviewer.",
  override: "Decisions disputed by the reviewer.",
};

/** Whose labels a source holds, in a phrase. */
export function labelSourceNote(source: string): string {
  return Object.hasOwn(LABEL_SOURCE_NOTES, source)
    ? LABEL_SOURCE_NOTES[source]
    : "";
}

/**
 * The one source that measures the two models (ADR-0032): annotations, by
 * two people blind to both. A review is of a call the deciding model sent
 * to review, an override of a decision a reviewer disputed: both favour the
 * shadowed model by construction.
 */
export const MEASURED_SOURCE = "annotation";

/** What the figures from reviews and overrides are, said beside them. */
export const UNMEASURED_CAVEAT =
  "Favours this model by construction: not a measurement.";

/** A model's label in words: "Interested"; one the API added first, as it is. */
export function labelName(label: string): string {
  return labelOf(REVIEW_LABEL_NAMES, label, (raw) => raw);
}

/** The labels in the order the comparison lists them. */
export const LABELS = ["INTERESTED", "UNCERTAIN", "DISENGAGED"] as const;

const DECISION_NAMES: Readonly<Record<string, string>> = {
  continue: "Continue",
  stop: "Stop",
  review: "Review",
};

/** A replayed decision in words: continue, stop or review. */
export function decisionName(decision: string): string {
  return labelOf(DECISION_NAMES, decision);
}

/**
 * The costly change (ADR-0032): a call the deciding model kept in the
 * campaign whose outreach this model would stop. The API lists it first.
 */
export function isCostlyChange(
  change: Pick<DecisionChangeOut, "before" | "after">,
): boolean {
  return change.before === "continue" && change.after === "stop";
}

const PERCENT = new Intl.NumberFormat("en", {
  style: "percent",
  maximumFractionDigits: 1,
});

/** Shown for a rate over no items: the API leaves its figures null. */
export const NOT_DEFINED = "not defined";

/** A rate's estimate as a percentage, or "not defined" over no items. */
export function formatRate(rate: Pick<RateOut, "estimate">): string {
  return rate.estimate === null ? NOT_DEFINED : PERCENT.format(rate.estimate);
}

/** A rate's 95% Wilson interval, "95% CI 12.5% – 47.1%", or '' over no items. */
export function rateInterval(rate: Pick<RateOut, "low" | "high">): string {
  if (rate.low === null || rate.high === null) {
    return "";
  }
  return `95% CI ${PERCENT.format(rate.low)} – ${PERCENT.format(rate.high)}`;
}

/** "3 of 4": a rate's count of its n. */
export function rateCount(rate: Pick<RateOut, "count" | "n">): string {
  return `${rate.count.toLocaleString("en")} of ${rate.n.toLocaleString("en")}`;
}

/** An exact McNemar p-value, to three places, or "< 0.001". */
export function formatPValue(p: number): string {
  return p < 0.001 ? "< 0.001" : p.toFixed(3);
}

/** A score to two places, as the assessment card shows one. */
export function formatScore(score: number): string {
  return score.toFixed(2);
}

/** How many days the comparison covers when the page opens: the last 30, today included. */
export const COMPARISON_DAYS = 30;

const DAY_MS = 86_400_000;

/** The UTC day (YYYY-MM-DD) an instant falls on. */
function utcDay(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

/** The period the comparison opens on: the last 30 whole UTC days, today included. */
export function defaultPeriod(now: number): { from: string; to: string } {
  return {
    from: utcDay(now - (COMPARISON_DAYS - 1) * DAY_MS),
    to: utcDay(now),
  };
}
