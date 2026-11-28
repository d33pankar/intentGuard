import type { DecisionInputOut } from "@intentguard/api-client";
import { channelName } from "@/lib/communications";
import { labelOf, titleCase } from "@/lib/format";

/*
 * Windows and fusion as the screens read them (ADR-0035). A campaign's
 * window policy is set when it is created and never changes. A
 * per-communication campaign decides each scored communication alone
 * (window `default`); a monthly or rolling one decides once per window over
 * every channel it heard from there, a missing channel left out, never
 * counted as zero. The API is the authority; these mirror its values, and a
 * value it adds first reads in words until it is named here.
 */

/** The window of every per-communication version. */
export const WINDOW_DEFAULT = "default";

/** The one series of a rolling campaign. */
export const ROLLING_WINDOW = "rolling_30d";

export type WindowPolicy = "per_communication" | "monthly" | "rolling_30d";

/** What each window policy does, as the campaign form offers it. */
export const WINDOW_POLICIES: readonly {
  value: WindowPolicy;
  label: string;
  description: string;
}[] = [
  {
    value: "per_communication",
    label: "Per communication",
    description:
      "Every scored communication decides on its own, from its own score, and makes the next version. Every product's default campaign decides this way.",
  },
  {
    value: "monthly",
    label: "Monthly",
    description:
      "One decision per calendar month of the event time, in UTC, fused over the channels heard from that month: a call and an email of October make October's decision, and a communication that changes the month's inputs makes its next version.",
  },
  {
    value: "rolling_30d",
    label: "Rolling 30 days",
    description:
      "One decision over the 30 days up to the customer's newest communication, by its event time (never today's date, so a replay gives the same answer), fused over the channels heard from in them.",
  },
];

/** Said wherever a campaign's window policy is chosen or shown. */
export const WINDOW_POLICY_FIXED =
  "Set when the campaign is created; it cannot change later.";

/**
 * How long an opt-out holds in a windowed campaign (ADR-0035, open question
 * 16): built as the plan's default until the product owner decides.
 */
export const WINDOW_OPT_OUT =
  "An opt-out stops its own window and, in a monthly campaign, also the month it was received; a later window starts again. This rule awaits the product owner's decision.";

/** The opt-out line for a windowed policy, or "" for one that decides per communication. */
export function windowPolicyOptOut(value: string): string {
  return value === "monthly" || value === "rolling_30d" ? WINDOW_OPT_OUT : "";
}

export function windowPolicyLabel(value: string): string {
  return (
    WINDOW_POLICIES.find((w) => w.value === value)?.label ?? titleCase(value)
  );
}

export function windowPolicyDescription(value: string): string {
  return WINDOW_POLICIES.find((w) => w.value === value)?.description ?? "";
}

/** The fields of a decision version that say which window it decides. */
export interface DecisionWindow {
  window_id: string;
  window_start: string | null;
  window_end: string | null;
}

/** Whether a version fused a window's channels: every window but `default`. */
export function isWindowed(
  decision: Pick<DecisionWindow, "window_id">,
): boolean {
  return decision.window_id !== WINDOW_DEFAULT;
}

const MONTH_ID = /^(\d{4})-(\d{2})$/;
const MONTH = new Intl.DateTimeFormat("en", {
  month: "long",
  year: "numeric",
  timeZone: "UTC",
});
const SHORT_MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
] as const;

/**
 * An instant read in UTC, whatever the browser's zone: "15 Oct 2026, 10:00
 * UTC", as windows are cut. Null for a missing or invalid value.
 */
export function utcText(value: string | null): string | null {
  const date = value ? new Date(value) : null;
  if (!date || Number.isNaN(date.getTime())) {
    return null;
  }
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getUTCDate()} ${SHORT_MONTHS[date.getUTCMonth()]} ${date.getUTCFullYear()}, ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())} UTC`;
}

/** A window's bounds in UTC: "1 May 2026, 00:00 UTC to 30 May 2026, 10:00 UTC", or null. */
export function windowBoundsText(window: DecisionWindow): string | null {
  const start = utcText(window.window_start);
  const end = utcText(window.window_end);
  return isWindowed(window) && start && end ? `${start} to ${end}` : null;
}

/** Whether two windows are one: the same id and the same start (a rolling series restarts). */
export function sameWindow(a: DecisionWindow, b: DecisionWindow): boolean {
  const start = (w: DecisionWindow) =>
    w.window_start === null ? null : Date.parse(w.window_start);
  return a.window_id === b.window_id && start(a) === start(b);
}

/**
 * A version's window in words: "Per communication", a month ("October
 * 2026", the UTC month its id `2026-10` names) or a rolling window by the
 * event it ends on, in UTC ("30 days to 15 Oct 2026, 10:00 UTC").
 */
export function windowText(decision: DecisionWindow): string {
  if (!isWindowed(decision)) {
    return "Per communication";
  }
  const month = MONTH_ID.exec(decision.window_id);
  if (month) {
    return MONTH.format(Date.UTC(Number(month[1]), Number(month[2]) - 1, 1));
  }
  if (decision.window_id === ROLLING_WINDOW) {
    return `30 days to ${utcText(decision.window_end) ?? "—"}`;
  }
  return titleCase(decision.window_id);
}

/** What an input was to a fused score (`availability`). */
const AVAILABILITY_LABELS: Readonly<Record<string, string>> = {
  present: "counted",
  no_signal: "not counted: a bare reply, no signal",
  unweighted: "not counted: its channel weighs 0",
  model_inactive: "not counted: its model is no longer active",
  opt_out: "opt-out: it stops the window",
};

export function availabilityText(availability: string): string {
  return labelOf(AVAILABILITY_LABELS, availability, (value) =>
    value.replace(/_/g, " "),
  );
}

/** A decision input as the screens list it. */
export type DecisionInputLine = Pick<
  DecisionInputOut,
  | "channel"
  | "score_used"
  | "score_kind"
  | "weight_used"
  | "availability"
  | "review_reason"
>;

/**
 * An input's renormalized share of the fused score (`weight_used`; a
 * version's counted inputs sum to 1): "0.40", "<0.01" for a counted sliver,
 * never "0.00", and "0" for an input that counts for nothing.
 */
export function shareText(weight: number): string {
  if (weight <= 0) {
    return "0";
  }
  return weight < 0.01 ? "<0.01" : weight.toFixed(2);
}

/**
 * An input's own review code in a few words, for its line, or null: the
 * inputs a held verdict had not read carry `verdict_contested` (ADR-0035).
 */
export function inputReasonText(reviewReason: string): string | null {
  return reviewReason === "verdict_contested"
    ? "new since the reviewer's verdict, and disagrees with it"
    : null;
}

/**
 * Whether a version fused its inputs by learned numbers (slice 4.9): its
 * score is the learned fusion of the inputs, not a weighted sum, and an
 * input's `weight_used` (average's share) does not weigh it.
 */
export function fusedByLearned(fusion: string | null | undefined): boolean {
  return fusion === "learned";
}

/**
 * One input in a line: "Email · 0.82 raw · share 0.50 · counted"; under a
 * learned fusion, no share, since no input's share weighs the score.
 */
export function inputText(
  input: DecisionInputLine,
  fusion?: string | null,
): string {
  return [
    channelName(input.channel),
    `${input.score_used.toFixed(2)} ${input.score_kind}`,
    fusedByLearned(fusion) ? null : `share ${shareText(input.weight_used)}`,
    availabilityText(input.availability),
    inputReasonText(input.review_reason),
  ]
    .filter(Boolean)
    .join(" · ");
}

/** Whether any input counted toward the fused score: else it is the no-signal 0.5. */
export function anyCounted(
  inputs: readonly Pick<DecisionInputOut, "availability">[],
): boolean {
  return inputs.some((input) => input.availability === "present");
}

/** The expected channels a version heard nothing from, or null for none. */
export function missingChannelsText(
  channels: readonly string[],
): string | null {
  return channels.length === 0 ? null : channels.map(channelName).join(", ");
}

/** How a policy fuses a window's channels, or a decision was fused (`fusion`). */
const FUSION_LABELS: Readonly<Record<string, string>> = {
  average: "Average",
  weighted: "Weighted",
  // A logistic regression whose numbers a fusion run fitted (slice 4.9).
  learned: "Learned",
};

export function fusionLabel(fusion: string): string {
  return labelOf(FUSION_LABELS, fusion);
}

/**
 * A policy version's fusion as it fuses: a version stored with `learned`
 * before 4.9 holds no numbers (`learned` null) and fuses as average.
 */
export function policyFusionLabel(
  policy: Pick<PolicyFusion, "fusion" | "learned">,
): string {
  return policy.fusion === "learned" && !policy.learned
    ? "Learned (fuses as average)"
    : fusionLabel(policy.fusion);
}

/** Which score of a channel a window reads (`within_channel`). */
export const WITHIN_CHANNEL = [
  { value: "latest", label: "The channel's newest scored communication" },
  {
    value: "mean",
    label: "The newest 20 scored communications per channel, averaged",
  },
] as const;

export type WithinChannel = (typeof WITHIN_CHANNEL)[number]["value"];

export function isWithinChannel(value: string): value is WithinChannel {
  return WITHIN_CHANNEL.some((w) => w.value === value);
}

/**
 * When a window is ready (slice 4.8, ADR-0035): it waits for `min_channels`
 * channels with a usable score, or until `cutoff_hours` after its first
 * communication was received, and then decides with what it has. An opt-out
 * never waits. The API holds the same bounds (422 outside them).
 */
export const MIN_CHANNELS = { min: 1, max: 4, default: 1 } as const;
export const CUTOFF_HOURS = { min: 1, max: 720, default: 72 } as const;

/** A window that waits for more channels (`WaitingWindowOut`). */
export interface WaitingWindow extends DecisionWindow {
  window_start: string;
  window_end: string;
  cutoff_at: string;
}

/**
 * A version's own review code for a window cut off with no valid channel
 * assessment: a review with no inputs, `to_stop` null and the no-signal 0.5.
 */
export const NO_VALID_INPUT = "no_valid_input";

/** What happens at the cutoff, said under every waiting line. */
export const WAITING_NOTE =
  "The policy needs more channels with a usable score than this window has. At the cutoff it decides with what it has (the check runs every five minutes); an opt-out never waits.";

/** A policy version's fusion fields. */
export interface PolicyFusion {
  fusion: string;
  channel_weights: Readonly<Record<string, number>>;
  expected_channels: readonly string[];
  within_channel: string;
  review_on_conflict: boolean;
  /** A learned fusion's numbers (slice 4.9), or null when the version holds none. */
  learned?: unknown;
  /** When a window is ready (slice 4.8); a version from before it decides at 1. */
  min_channels?: number;
  cutoff_hours?: number;
}

/**
 * A version's readiness in words, or null when it decides at the first
 * channel: "waits for 2 channels, at most 24 h".
 */
export function readinessSummary(
  policy: Pick<PolicyFusion, "min_channels" | "cutoff_hours">,
): string | null {
  const needed = policy.min_channels ?? MIN_CHANNELS.default;
  if (needed <= 1) {
    return null;
  }
  return `waits for ${needed} channels, at most ${policy.cutoff_hours ?? CUTOFF_HOURS.default} h`;
}

/** A channel's weight under `weighted`: one the policy does not name weighs 1. */
export function channelWeight(
  weights: Readonly<Record<string, number>>,
  channel: string,
): number {
  return Object.hasOwn(weights, channel) ? weights[channel] : 1;
}

const WEIGHT = new Intl.NumberFormat("en", { maximumFractionDigits: 3 });

/**
 * A policy version's fusion in a line, for the versions table:
 * "Weighted: call 2, email 1, chat 1, form 0.5 · expects email · newest per
 * channel · conflicts to review".
 */
export function fusionSummary(
  policy: PolicyFusion,
  channels: readonly string[],
): string {
  const how =
    policy.fusion === "weighted"
      ? `Weighted: ${channels
          .map(
            (c) =>
              `${c} ${WEIGHT.format(channelWeight(policy.channel_weights, c))}`,
          )
          .join(", ")}`
      : policyFusionLabel(policy);
  return [
    how,
    policy.expected_channels.length > 0
      ? `expects ${policy.expected_channels.join(", ")}`
      : null,
    policy.within_channel === "mean"
      ? "newest 20 averaged per channel"
      : "newest per channel",
    policy.review_on_conflict ? "conflicts to review" : "conflicts fused",
    readinessSummary(policy),
  ]
    .filter(Boolean)
    .join(" · ");
}
