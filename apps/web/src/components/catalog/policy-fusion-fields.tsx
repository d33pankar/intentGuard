"use client";

import type { Channel, PolicyOut } from "@intentguard/api-client";
import { Controller, type UseFormReturn } from "react-hook-form";
import { z } from "zod";
import {
  type LearnedBlock,
  PolicyLearnedNumbers,
} from "@/components/catalog/policy-learned-field";
import { PolicyReadinessFields } from "@/components/catalog/policy-readiness-fields";
import type {
  PolicyParsed,
  PolicyValues,
} from "@/components/catalog/policy-version-form";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldError,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { problemFields } from "@/lib/api/errors";
import {
  COMMUNICATION_CHANNELS,
  channelName,
  isChannel,
} from "@/lib/communications";
import {
  channelWeight,
  isWithinChannel,
  WITHIN_CHANNEL,
  type WithinChannel,
} from "@/lib/windows";

/*
 * How a windowed campaign fuses a window's channels (ADR-0035): the fusion
 * (`learned` only with its numbers, read-only, slice 4.9), each channel's
 * weight under `weighted`, the channels a decision reports
 * missing, which of a channel's communications count, and whether
 * conflicting channels wait for a person; and when a window is ready to
 * decide (`policy-readiness-fields`, slice 4.8). A per-communication
 * campaign never reads them: its form shows none and a new version keeps
 * the current version's.
 */

/**
 * The fusions a version may name. `learned` needs its numbers, which come
 * only from the current version or a fusion run (slice 4.9): the select
 * offers it only when the form holds them.
 */
export const FUSIONS = ["average", "weighted", "learned"] as const;

export type Fusion = (typeof FUSIONS)[number];

const FUSION_OPTIONS: Readonly<Record<Fusion, string>> = {
  average: "Average",
  weighted: "Weighted by channel",
  learned: "Learned from a fusion run",
};

const FUSION_NOTES: Readonly<Record<Fusion, string>> = {
  average:
    "The mean score over the channels heard from in the window; a channel not heard from adds nothing, never a zero.",
  weighted:
    "The mean score weighted per channel, renormalized over the channels heard from in the window: a channel not heard from adds nothing, never a zero.",
  learned:
    "A logistic regression over each channel's score and whether it was heard from, fitted by a fusion run: its numbers are below.",
};

/** The fusions the select offers: `learned` only while the form holds its numbers. */
export function offeredFusions(hasLearned: boolean): Fusion[] {
  return FUSIONS.filter((f) => f !== "learned" || hasLearned);
}

/** The largest weight the API takes (ADR-0035). */
export const MAX_WEIGHT = 1_000_000;

/** The smallest weight above 0 the API takes: a weight is 0 or at least this. */
export const MIN_WEIGHT = 0.000001;

/** A weight as its input holds it: checked only under `weighted` (`checkWeights`). */
const rawWeight = z.union([z.string(), z.number()]);

type RawWeights = Readonly<Record<Channel, string | number>>;

/** The fusion fields of the policy form's schema. */
export const fusionShape = {
  fusion: z.enum(FUSIONS),
  // Every channel's weight under `weighted`; the API weighs a channel it is not sent 1.
  channel_weights: z.object({
    call: rawWeight,
    email: rawWeight,
    chat: rawWeight,
    form: rawWeight,
  }),
  expected_channels: z.array(z.enum(COMMUNICATION_CHANNELS)).default([]),
  within_channel: z.enum(["latest", "mean"]).default("latest"),
  review_on_conflict: z.boolean().default(true),
};

export const ALL_ZERO =
  "The weights cannot all be 0: give a channel a weight above 0.";

/** A weight as a number, or why it cannot be one. A blank is refused, never read as 0. */
function readWeight(
  channel: Channel,
  raw: string | number,
): number | { problem: string } {
  const name = channelName(channel);
  const text = typeof raw === "number" ? String(raw) : raw.trim();
  if (text === "") {
    return {
      problem: `Give the ${name} weight (1 counts it as much as the others)`,
    };
  }
  const value = Number(text);
  if (!Number.isFinite(value)) {
    return { problem: `The ${name} weight must be a number` };
  }
  if (value < 0) {
    return { problem: `The ${name} weight is 0 or more` };
  }
  if (value > 0 && value < MIN_WEIGHT) {
    return { problem: `The ${name} weight is 0, or at least 0.000001` };
  }
  if (value > MAX_WEIGHT) {
    return { problem: `The ${name} weight is at most 1,000,000` };
  }
  return value;
}

/**
 * The weights' rules, read only under `weighted`: under `average` they are
 * hidden and never sent, so they can block nothing. Each is a number from 0
 * to 1,000,000, and not all are 0.
 */
export function checkWeights(
  values: { fusion: string; channel_weights: RawWeights },
  ctx: z.RefinementCtx,
): void {
  if (values.fusion !== "weighted") {
    return;
  }
  const read = COMMUNICATION_CHANNELS.map((channel) => {
    const weight = readWeight(channel, values.channel_weights[channel]);
    if (typeof weight !== "number") {
      ctx.addIssue({
        code: "custom",
        message: weight.problem,
        path: ["channel_weights", channel],
      });
    }
    return weight;
  });
  if (read.every((weight) => weight === 0)) {
    ctx.addIssue({
      code: "custom",
      message: ALL_ZERO,
      path: ["channel_weights"],
    });
  }
}

/**
 * The weights a version sends: each channel the current version names, a
 * fusion run filled (`named`, its weights as it chose them, 1 included),
 * and any other whose weight is not the default 1, so a save that changes
 * nothing sends what is stored.
 */
function weightsBody(
  entered: RawWeights,
  stored: Readonly<Record<string, number>>,
  named: readonly string[],
): Record<string, number> {
  return Object.fromEntries(
    COMMUNICATION_CHANNELS.flatMap((channel) => {
      const weight = Number(entered[channel]);
      return Object.hasOwn(stored, channel) ||
        named.includes(channel) ||
        weight !== 1
        ? [[channel, weight]]
        : [];
    }),
  );
}

/**
 * The fusion fields as the current version holds them. A version stored
 * with `learned` and its numbers fuses by them (slice 4.9); one stored with
 * `learned` before 4.9 has none and fuses as `average`, so the form offers
 * that. A channel it does not weigh weighs 1.
 */
export function fusionDefaults(current: PolicyOut | undefined) {
  const weights = current?.channel_weights ?? {};
  const expected = current?.expected_channels ?? [];
  const within = current?.within_channel ?? "latest";
  const stored = FUSIONS.find((f) => f === current?.fusion) ?? "average";
  return {
    fusion: (stored === "learned" && !current?.learned
      ? "average"
      : stored) as Fusion,
    channel_weights: {
      call: channelWeight(weights, "call"),
      email: channelWeight(weights, "email"),
      chat: channelWeight(weights, "chat"),
      form: channelWeight(weights, "form"),
    },
    expected_channels: COMMUNICATION_CHANNELS.filter((c) =>
      expected.includes(c),
    ),
    within_channel: (isWithinChannel(within)
      ? within
      : "latest") as WithinChannel,
    review_on_conflict: current?.review_on_conflict ?? true,
  };
}

/**
 * The expected channels in the order the current version lists them (the
 * order a decision reports them missing), any newly chosen after them in
 * the channels' order.
 */
function orderedChannels(
  chosen: readonly string[],
  stored: readonly string[],
): Channel[] {
  const kept = stored.filter(isChannel).filter((c) => chosen.includes(c));
  const added = COMMUNICATION_CHANNELS.filter(
    (c) => chosen.includes(c) && !kept.includes(c),
  );
  return [...kept, ...added];
}

/** The fusion fields as a version sends them. */
export interface FusionBody {
  fusion: Fusion;
  channel_weights: Record<string, number>;
  expected_channels: Channel[];
  within_channel: WithinChannel;
  review_on_conflict: boolean;
}

/**
 * The current version's fusion fields, unchanged: what a per-communication
 * campaign's new version keeps, since it never reads them. A stored
 * `learned` without its numbers is sent as `average`, how it fuses (the API
 * refuses `learned` without them); with them, as `learned`.
 */
export function storedFusion(current: PolicyOut | undefined): FusionBody {
  const defaults = fusionDefaults(current);
  return {
    fusion: defaults.fusion,
    channel_weights: { ...(current?.channel_weights ?? {}) },
    expected_channels: (current?.expected_channels ?? []).filter(isChannel),
    within_channel: defaults.within_channel,
    review_on_conflict: defaults.review_on_conflict,
  };
}

/**
 * What the version sends. A per-communication campaign keeps the stored
 * fields; a windowed one sends the form's, with the weights it shows under
 * `weighted` (each channel a fusion run filled named, `named`) and, under
 * `average` or `learned`, which read none, the stored ones.
 */
export function fusionBody(
  values: PolicyParsed,
  current: PolicyOut | undefined,
  windowed: boolean,
  named: readonly string[] = [],
): FusionBody {
  if (!windowed) {
    return storedFusion(current);
  }
  const stored = current?.channel_weights ?? {};
  return {
    fusion: values.fusion,
    channel_weights:
      values.fusion === "weighted"
        ? weightsBody(values.channel_weights, stored, named)
        : { ...stored },
    expected_channels: orderedChannels(
      values.expected_channels,
      current?.expected_channels ?? [],
    ),
    within_channel: values.within_channel,
    review_on_conflict: values.review_on_conflict,
  };
}

/** A form field a fusion refusal can name. */
export type FusionField =
  | "fusion"
  | "channel_weights"
  | `channel_weights.${Channel}`
  | "expected_channels"
  | "within_channel";

/**
 * The fusion field a refusal names, with the API's message, or null: one
 * channel's weight when the refusal names it (`channel_weights.call`).
 * A weight refused while the weights are hidden (under `average`) shows on
 * the Fusion select.
 */
export function fusionRefusal(
  error: unknown,
  weighted: boolean,
): { name: FusionField; message: string } | null {
  for (const name of [
    "fusion",
    "channel_weights",
    "expected_channels",
    "within_channel",
  ] as const) {
    const found = problemFields(error).find((f) =>
      f.field.split(".").includes(name),
    );
    if (!found) {
      continue;
    }
    if (name !== "channel_weights") {
      return { name, message: found.message };
    }
    if (!weighted) {
      return { name: "fusion", message: found.message };
    }
    const parts = found.field.split(".");
    // The schema names the channel in the field (`channel_weights.call`); the
    // service's rule names it in its message ("the weight of call must be …").
    const channel =
      parts[parts.indexOf(name) + 1] ??
      /\bthe weight of (\w+)\b/.exec(found.message)?.[1];
    return {
      name: isChannel(channel ?? "")
        ? `channel_weights.${channel as Channel}`
        : name,
      message: found.message,
    };
  }
  return null;
}

type PolicyForm = UseFormReturn<PolicyValues, unknown, PolicyParsed>;

/** What the fusion fields report to the form: an edit a fusion run's fill depends on. */
export type FusionEdit =
  | "fusion"
  | "channel_weights"
  | "within_channel"
  | "review_on_conflict";

/**
 * The fusion fields, explained; `windowed` says whether this campaign reads
 * them. `learned` is the block the form holds (the current version's, or
 * one filled from a fusion run): only then does the select offer `learned`,
 * whose numbers show read-only.
 */
export function PolicyFusionFields({
  form,
  windowed,
  learned = null,
  linkRuns = false,
  onEdited,
}: {
  form: PolicyForm;
  windowed: boolean;
  learned?: LearnedBlock | null;
  /** Whether the member reads research runs: the run that fitted the numbers is a link. */
  linkRuns?: boolean;
  onEdited?: (field: FusionEdit) => void;
}) {
  const { errors } = form.formState;
  const fusion = form.watch("fusion") ?? "average";
  if (!windowed) {
    return (
      <p
        className="text-xs text-muted-foreground sm:col-span-3"
        data-testid="policy-fusion-scope"
      >
        This campaign decides per communication, so it never reads how a
        window&apos;s channels are fused, nor how many it waits for; a new
        version keeps the current version&apos;s settings.
      </p>
    );
  }
  return (
    <FieldSet
      className="gap-4 sm:col-span-3"
      data-testid="policy-fusion-fields"
    >
      <FieldLegend>Channels in a window</FieldLegend>
      <FieldDescription data-testid="policy-fusion-scope">
        This campaign decides once per window over every channel it heard from
        there. An opt-out in the window stops it whatever these say.
      </FieldDescription>
      <div className="grid gap-4 sm:grid-cols-3">
        <FusionField
          form={form}
          hasLearned={learned !== null}
          onEdited={onEdited}
        />
        <Field data-invalid={errors.within_channel ? true : undefined}>
          <FieldLabel htmlFor="policy-within-channel">
            Within a channel
          </FieldLabel>
          <NativeSelect
            className="w-full"
            id="policy-within-channel"
            {...form.register("within_channel", {
              onChange: () => onEdited?.("within_channel"),
            })}
            aria-invalid={errors.within_channel ? true : undefined}
          >
            {WITHIN_CHANNEL.map((w) => (
              <NativeSelectOption key={w.value} value={w.value}>
                {w.label}
              </NativeSelectOption>
            ))}
          </NativeSelect>
          <FieldDescription>
            Which of a channel&apos;s communications in the window give its
            score: its newest scored one, or the newest 20 scored communications
            per channel, averaged. A bare reply stands for its channel only when
            the channel has nothing else.
          </FieldDescription>
          {errors.within_channel ? (
            <FieldError role="alert">
              {errors.within_channel.message}
            </FieldError>
          ) : null}
        </Field>
        <ConflictField form={form} onEdited={onEdited} />
      </div>
      {fusion === "weighted" ? (
        <WeightFields form={form} onEdited={onEdited} />
      ) : null}
      {fusion === "learned" && learned ? (
        <PolicyLearnedNumbers block={learned} linkRuns={linkRuns} />
      ) : null}
      <ExpectedChannelsField form={form} />
      <PolicyReadinessFields form={form} />
    </FieldSet>
  );
}

/**
 * The Fusion select, controlled so that a fill from a fusion run shows its
 * fusion at once, `learned` included, whose option it adds in the same
 * render.
 */
function FusionField({
  form,
  hasLearned,
  onEdited,
}: {
  form: PolicyForm;
  hasLearned: boolean;
  onEdited?: (field: FusionEdit) => void;
}) {
  const { errors } = form.formState;
  return (
    <Controller
      name="fusion"
      control={form.control}
      render={({ field }) => (
        <Field data-invalid={errors.fusion ? true : undefined}>
          <FieldLabel htmlFor="policy-fusion">Fusion</FieldLabel>
          <NativeSelect
            className="w-full"
            id="policy-fusion"
            name={field.name}
            ref={field.ref}
            value={field.value}
            onBlur={field.onBlur}
            onChange={(e) => {
              field.onChange(e.target.value);
              onEdited?.("fusion");
            }}
            aria-invalid={errors.fusion ? true : undefined}
          >
            {offeredFusions(hasLearned).map((f) => (
              <NativeSelectOption key={f} value={f}>
                {FUSION_OPTIONS[f]}
              </NativeSelectOption>
            ))}
          </NativeSelect>
          <FieldDescription>
            {FUSION_NOTES[field.value] ?? FUSION_NOTES.average}
          </FieldDescription>
          {errors.fusion ? (
            <FieldError role="alert">{errors.fusion.message}</FieldError>
          ) : null}
        </Field>
      )}
    />
  );
}

/** Each channel's weight under `weighted`, with the refusal of all at 0. */
function WeightFields({
  form,
  onEdited,
}: {
  form: PolicyForm;
  onEdited?: (field: FusionEdit) => void;
}) {
  const { errors } = form.formState;
  const all = errors.channel_weights?.message;
  return (
    <FieldSet
      className="gap-2"
      data-invalid={errors.channel_weights ? true : undefined}
      data-testid="policy-weights"
    >
      <FieldLegend variant="label">Weights</FieldLegend>
      <div className="grid gap-3 sm:grid-cols-4">
        {COMMUNICATION_CHANNELS.map((channel) => {
          const error = errors.channel_weights?.[channel]?.message;
          return (
            <Field key={channel} data-invalid={error ? true : undefined}>
              <FieldLabel htmlFor={`policy-weight-${channel}`}>
                {channelName(channel)} weight
              </FieldLabel>
              <Input
                id={`policy-weight-${channel}`}
                type="number"
                inputMode="decimal"
                min="0"
                step="0.1"
                {...form.register(`channel_weights.${channel}`, {
                  onChange: () => onEdited?.("channel_weights"),
                })}
                aria-invalid={error ? true : undefined}
              />
              {error ? <FieldError role="alert">{error}</FieldError> : null}
            </Field>
          );
        })}
      </div>
      <FieldDescription>
        0, or from 0.000001 to 1,000,000; not all 0. A channel at 0 counts for
        nothing; equal weights fuse as the average. Each counted input&apos;s
        share of the fused score is its weight over the channels heard from.
      </FieldDescription>
      {all ? <FieldError role="alert">{all}</FieldError> : null}
    </FieldSet>
  );
}

/** The channels a decision names as missing when the window heard nothing from them. */
function ExpectedChannelsField({ form }: { form: PolicyForm }) {
  return (
    <Controller
      name="expected_channels"
      control={form.control}
      render={({ field, fieldState }) => {
        const chosen: readonly string[] = field.value ?? [];
        return (
          <FieldSet
            className="gap-2"
            data-invalid={fieldState.error ? true : undefined}
            data-testid="policy-expected-channels"
          >
            <FieldLegend variant="label">Expected channels</FieldLegend>
            <div className="flex flex-wrap gap-x-6 gap-y-2">
              {COMMUNICATION_CHANNELS.map((channel) => {
                const id = `policy-expected-${channel}`;
                return (
                  <Field
                    key={channel}
                    orientation="horizontal"
                    className="w-auto"
                  >
                    <Checkbox
                      id={id}
                      checked={chosen.includes(channel)}
                      onCheckedChange={(next) =>
                        field.onChange(
                          next
                            ? [...chosen, channel]
                            : chosen.filter((c) => c !== channel),
                        )
                      }
                    />
                    <FieldLabel htmlFor={id} className="font-normal">
                      {channelName(channel)}
                    </FieldLabel>
                  </Field>
                );
              })}
            </div>
            <FieldDescription>
              A decision lists an expected channel it heard nothing from as
              missing, and still decides on the others. None by default.
            </FieldDescription>
            {fieldState.error ? (
              <FieldError role="alert">{fieldState.error.message}</FieldError>
            ) : null}
          </FieldSet>
        );
      }}
    />
  );
}

/** Whether an Interested and a Disengaged channel in one window wait for a person. */
function ConflictField({
  form,
  onEdited,
}: {
  form: PolicyForm;
  onEdited?: (field: FusionEdit) => void;
}) {
  return (
    <Controller
      name="review_on_conflict"
      control={form.control}
      render={({ field }) => (
        <Field orientation="horizontal" className="items-start">
          <Checkbox
            id="policy-review-on-conflict"
            checked={field.value ?? true}
            onCheckedChange={(next) => {
              field.onChange(next);
              onEdited?.("review_on_conflict");
            }}
          />
          <FieldContent>
            <FieldLabel
              htmlFor="policy-review-on-conflict"
              className="font-normal"
            >
              Send conflicting channels to review
            </FieldLabel>
            <FieldDescription>
              A window with an Interested channel and a Disengaged one waits for
              a person, whatever the fused score. Off, the fused score decides.
            </FieldDescription>
          </FieldContent>
        </Field>
      )}
    />
  );
}
