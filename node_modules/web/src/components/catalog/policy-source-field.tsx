"use client";

import {
  type ExperimentRunDetailOut,
  type ExperimentRunOut,
  experimentRunsGetOptions,
  experimentRunsListOptions,
  type ThresholdChoiceOut,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import type { NamedModel } from "@/components/catalog/score-kind-field";
import { Button } from "@/components/ui/button";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { problemMessage } from "@/lib/api/errors";
import { splitName } from "@/lib/datasets/versions";
import { type FusionFillKind, fusionFills } from "@/lib/experiments/fusion";
import { runHref } from "@/lib/experiments/routes";
import {
  choiceOptionLabel,
  fillableChoices,
  runsForStyle,
} from "@/lib/experiments/thresholds";
import {
  isScoreKind,
  runKindLabel,
  runPurposeLabel,
  type ScoreKind,
} from "@/lib/experiments/vocabulary";
import { formatDate } from "@/lib/format";
import { shortId } from "@/lib/models";
import {
  BAND,
  bandNumbers,
  type FillKind,
  type PolicySource,
} from "@/lib/policy-source";
import { isWithinChannel, type WithinChannel } from "@/lib/windows";

/*
 * "Fill from a run" (ADR-0033, slice 4.9): the threshold runs of the model
 * the version names, and for a windowed campaign its fusion runs too, read
 * with `research.manage`. One of a threshold run's two-way or three-way
 * choices fills the threshold, the band, the costs and the score (never the
 * analytic row: it is a comparison); a fusion run fills `weighted`'s
 * weights, or `learned`'s numbers when it fitted them, and the score. The
 * version names the run. Members without research access type the numbers
 * (never the learned ones); every member reads where the numbers come from.
 */

/** How many of the model's runs of each kind the picker offers, newest first. */
export const SOURCE_RUNS_SHOWN = 100;

type SourceRun = Pick<ExperimentRunOut, "id" | "name">;

/** What filling from a run sets: the run named, what it chose, the score it read. */
export type SourceFill =
  | {
      kind: "threshold";
      run: SourceRun;
      choice: ThresholdChoiceOut;
      scoreKind: ScoreKind;
    }
  | {
      kind: "weighted";
      run: SourceRun;
      /** The weights per channel the run chose, as it records them. */
      weights: Record<string, number>;
      /** How every method of the run decided: the version decides so too. */
      decided: FusionDecided;
      scoreKind: ScoreKind;
      label: string;
    }
  | {
      kind: "learned";
      run: SourceRun;
      /** The learned block as the run records it: posted verbatim in `config.learned`. */
      learned: Record<string, unknown>;
      decided: FusionDecided;
      scoreKind: ScoreKind;
      label: string;
    };

/**
 * How a fusion run's methods decided (its `settings`): the band, which of a
 * channel's communications count, and whether conflicts go to review. A
 * version filled from the run decides the same way, or the API refuses it.
 */
export interface FusionDecided {
  band: Record<(typeof BAND)[number], number>;
  withinChannel: WithinChannel;
  reviewOnConflict: boolean;
}

/** The run's way of deciding, or null when its settings do not state one the form can hold. */
function decidedBy(
  settings: NonNullable<ExperimentRunDetailOut["fusion"]>["settings"],
): FusionDecided | null {
  const band = bandNumbers(settings.band);
  return band && isWithinChannel(settings.within_channel)
    ? {
        band,
        withinChannel: settings.within_channel,
        reviewOnConflict: settings.review_on_conflict,
      }
    : null;
}

/**
 * Why a fusion run's settings cannot fill a version, in words, or null when
 * they can: a version from the run must decide as its methods did, and the
 * form holds only a whole band and the rules it knows.
 */
export function undecidableText(
  settings: NonNullable<ExperimentRunDetailOut["fusion"]>["settings"],
): string | null {
  const missing = BAND.filter(
    (name) =>
      typeof settings.band[name] !== "number" ||
      !Number.isFinite(settings.band[name]),
  );
  if (missing.length > 0) {
    const names = missing.map((name) => BAND_NAMES[name]).join(", ");
    return `This run does not record its band (${names} missing), so no version can decide as it did: its numbers cannot fill the version.`;
  }
  if (!isWithinChannel(settings.within_channel)) {
    return `This run read each channel by a rule this form does not know (${settings.within_channel || "none recorded"}), so no version can decide as it did: its numbers cannot fill the version.`;
  }
  return null;
}

const BAND_NAMES: Readonly<Record<(typeof BAND)[number], string>> = {
  threshold: "threshold",
  review_low: "review low",
  review_high: "review high",
};

/** The fill a fusion run's choice makes, or null when the run holds no such choice. */
function fusionFill(
  run: ExperimentRunDetailOut,
  kind: FusionFillKind,
  scoreKind: ScoreKind,
): SourceFill | null {
  const block = run.fusion;
  const offered = block
    ? fusionFills(block).find((f) => f.kind === kind)
    : null;
  const decided = block ? decidedBy(block.settings) : null;
  if (!block || !offered || !decided) {
    return null;
  }
  if (kind === "weighted") {
    return {
      kind,
      run,
      weights: block.choices.weighted.weights,
      decided,
      scoreKind,
      label: offered.label,
    };
  }
  const learned = block.choices.learned.learned;
  return learned
    ? { kind, run, learned, decided, scoreKind, label: offered.label }
    : null;
}

function runOptionLabel(run: ExperimentRunOut): string {
  return [
    `${run.name} (${shortId(run.id)})`,
    runKindLabel(run.kind).toLowerCase(),
    splitName(run.split).toLowerCase(),
    runPurposeLabel(run.purpose).toLowerCase(),
    formatDate(run.created_at),
  ].join(" · ");
}

/** A run the version names: a link for research members, its short id for the others. */
function RunMention({
  runId,
  runName,
  linked,
}: {
  runId: string;
  runName: string | null;
  linked: boolean;
}) {
  const text = runName
    ? `${runName} (${shortId(runId)})`
    : `run ${shortId(runId)}`;
  return linked ? (
    <Link className="underline" href={runHref(runId)}>
      {text}
    </Link>
  ) : (
    <span className="font-mono text-xs">{text}</span>
  );
}

/** What a version stated by hand does with its costs (ADR-0033). */
const BY_HAND_COSTS =
  "Its costs are recorded with the version; the engine never reads them.";

/** What editing clears after a fill, by what the run filled. */
const FILLED_CLEARS: Readonly<Record<FillKind, string>> = {
  threshold:
    "Editing the threshold, the band, a cost, the score or the model clears the run",
  weighted:
    "Editing the threshold, the band, a weight, the fusion, the rule within a channel, the conflict setting, the score or the model clears the run",
  learned:
    "Editing the threshold, the band, the fusion, the rule within a channel, the conflict setting, the score or the model clears the run",
};

/** Where the version's numbers come from, in a sentence. */
function SourceStatus({
  source,
  linked,
}: {
  source: PolicySource;
  linked: boolean;
}) {
  switch (source.state) {
    case "carried":
      return (
        <>
          The current version&apos;s numbers come from{" "}
          <RunMention runId={source.runId} runName={null} linked={linked} />:
          this version names it too while its{" "}
          {source.kind === "threshold"
            ? "threshold, band, costs, score and model"
            : "threshold, band, costs, fusion, weights, rule within a channel, conflict setting, score and model"}{" "}
          stay as they are.
        </>
      );
    case "filled":
      return (
        <>
          Filled from{" "}
          <RunMention
            runId={source.runId}
            runName={source.runName}
            linked={linked}
          />{" "}
          ({source.choice}). {FILLED_CLEARS[source.kind]}: the version then
          states its numbers by hand.
        </>
      );
    case "cleared":
      return (
        <>
          You changed {source.edited}, so this version no longer names{" "}
          <RunMention
            runId={source.runId}
            runName={source.runName}
            linked={linked}
          />
          : it states its numbers by hand. {BY_HAND_COSTS}
          {linked ? " Fill again to name a run." : ""}
        </>
      );
    default:
      return linked ? (
        <>
          The numbers are stated by hand unless you fill them from a run.{" "}
          {BY_HAND_COSTS}
        </>
      ) : (
        <>
          The numbers are stated by hand: filling them from a run is for members
          who manage research. {BY_HAND_COSTS}
        </>
      );
  }
}

/**
 * The model's threshold runs and, with `fusion`, its fusion runs, newest
 * first: what the picker offers once the style filter applies.
 */
function useSourceRuns(model: NamedModel, fusion: boolean) {
  const query = { model_version_id: model.id, limit: SOURCE_RUNS_SHOWN };
  const threshold = useQuery(
    experimentRunsListOptions({ query: { kind: "threshold", ...query } }),
  );
  const fused = useQuery({
    ...experimentRunsListOptions({ query: { kind: "fusion", ...query } }),
    enabled: fusion,
  });
  const lists = fusion ? [threshold, fused] : [threshold];
  const listed = lists
    .flatMap((list) => list.data?.data?.items ?? [])
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  return {
    pending: lists.some((list) => list.isPending),
    error: lists.find((list) => list.isError)?.error ?? null,
    listed,
    more: lists.some((list) => Boolean(list.data?.data?.next_cursor)),
  };
}

/** A run's choices as the Choice select offers them: by index for a threshold run, by kind for a fusion run. */
function runChoices(
  run: ExperimentRunDetailOut | undefined,
): { value: string; label: string }[] {
  if (run?.kind === "fusion" && run.fusion) {
    return fusionFills(run.fusion).map((f) => ({
      value: f.kind,
      label: f.label,
    }));
  }
  return run?.threshold
    ? fillableChoices(run.threshold).map(({ index, choice }) => ({
        value: String(index),
        label: choiceOptionLabel(choice),
      }))
    : [];
}

/** The fill the chosen choice makes, or null until one is chosen. */
function chosenFill(
  run: ExperimentRunDetailOut | undefined,
  chosen: string,
): SourceFill | null {
  const scoreKind = (run?.kind === "fusion" ? run.fusion : run?.threshold)
    ?.score_kind;
  if (!run || !chosen || !scoreKind || !isScoreKind(scoreKind)) {
    return null;
  }
  if (run.kind === "fusion") {
    return chosen === "weighted" || chosen === "learned"
      ? fusionFill(run, chosen, scoreKind)
      : null;
  }
  const picked = run.threshold
    ? fillableChoices(run.threshold).find((c) => String(c.index) === chosen)
    : undefined;
  return picked
    ? { kind: "threshold", run, choice: picked.choice, scoreKind }
    : null;
}

/** Why a chosen run offers less than it might: no threshold choice, or learned not run. */
function RunNotes({ run }: { run: ExperimentRunDetailOut }) {
  if (run.kind === "fusion") {
    const learned = run.fusion?.choices.learned;
    return learned && learned.status !== "fitted" ? (
      <p
        className="text-sm text-muted-foreground"
        data-testid="policy-source-learned-not-run"
      >
        This run did not fit learned numbers
        {learned.reason ? ` (${learned.reason})` : ""}: only its weights can
        fill the version.
      </p>
    ) : null;
  }
  return runChoices(run).length === 0 ? (
    <p className="text-sm text-muted-foreground">
      This run holds no two-way or three-way choice to fill from.
    </p>
  ) : null;
}

/** The model's runs for its own style, a run's choices, and the button that fills them. */
function SourcePicker({
  model,
  style,
  fusion,
  onFill,
}: {
  model: NamedModel;
  style: string | undefined;
  /** Whether fusion runs are offered too: the campaign fuses its windows. */
  fusion: boolean;
  onFill: (fill: SourceFill) => void;
}) {
  const runId = useId();
  const choiceId = useId();
  const undecidableId = useId();
  const [chosenRun, setChosenRun] = useState("");
  const [chosenChoice, setChosenChoice] = useState("");
  const runs = useSourceRuns(model, fusion);
  const detail = useQuery({
    ...experimentRunsGetOptions({ path: { run_id: chosenRun } }),
    enabled: chosenRun !== "",
  });
  const kinds = fusion ? "threshold and fusion runs" : "threshold runs";
  if (runs.pending) {
    return (
      <p className="text-sm text-muted-foreground">
        Reading this model&apos;s {kinds}…
      </p>
    );
  }
  if (runs.error) {
    return (
      <p className="text-sm text-destructive" data-testid="policy-source-error">
        The {kinds} could not be read ({problemMessage(runs.error)}): type the
        numbers by hand, or reload the page.
      </p>
    );
  }
  const offered = runsForStyle(runs.listed, style);
  const otherStyles = runs.listed.length - offered.length;
  const loaded = detail.data?.data;
  const run = loaded?.id === chosenRun ? loaded : undefined;
  const choices = runChoices(run);
  const fill = chosenFill(run, chosenChoice);
  const undecidable =
    run?.kind === "fusion" && run.fusion
      ? undecidableText(run.fusion.settings)
      : null;
  return (
    <div className="space-y-2">
      {offered.length === 0 ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="policy-source-empty"
        >
          {fusion
            ? "No threshold or fusion run of this model is recorded for the prompt style it scores with: type the numbers by hand."
            : "No threshold run of this model is recorded for the prompt style it scores with: type the numbers by hand."}
        </p>
      ) : (
        <div className="grid items-end gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]">
          <Field>
            <FieldLabel htmlFor={runId}>Run</FieldLabel>
            <NativeSelect
              className="w-full"
              id={runId}
              value={chosenRun}
              onChange={(e) => {
                setChosenRun(e.target.value);
                setChosenChoice("");
              }}
            >
              <NativeSelectOption value="">Choose a run</NativeSelectOption>
              {offered.map((r) => (
                <NativeSelectOption key={r.id} value={r.id}>
                  {runOptionLabel(r)}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
          <Field>
            <FieldLabel htmlFor={choiceId}>Choice</FieldLabel>
            <NativeSelect
              className="w-full"
              id={choiceId}
              value={chosenChoice}
              disabled={choices.length === 0}
              onChange={(e) => setChosenChoice(e.target.value)}
            >
              <NativeSelectOption value="">
                {!chosenRun
                  ? "—"
                  : run?.kind === "fusion"
                    ? "Choose weighted or learned"
                    : "Choose a cost ratio and objective"}
              </NativeSelectOption>
              {choices.map((choice) => (
                <NativeSelectOption key={choice.value} value={choice.value}>
                  {choice.label}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
          <Button
            type="button"
            variant="outline"
            disabled={fill === null}
            aria-describedby={undecidable ? undecidableId : undefined}
            onClick={() => (fill ? onFill(fill) : undefined)}
          >
            Fill the numbers
          </Button>
        </div>
      )}
      {undecidable ? (
        <p
          id={undecidableId}
          className="text-sm text-muted-foreground"
          data-testid="policy-source-undecidable"
        >
          {undecidable}
        </p>
      ) : null}
      {chosenRun && detail.isPending ? (
        <p className="text-sm text-muted-foreground">
          Reading the run&apos;s choices…
        </p>
      ) : null}
      {chosenRun && detail.isError ? (
        <p className="text-sm text-destructive">
          The run could not be read ({problemMessage(detail.error)}).
        </p>
      ) : null}
      {run ? <RunNotes run={run} /> : null}
      {otherStyles > 0 || runs.more ? (
        <p className="text-xs text-muted-foreground">
          {otherStyles > 0
            ? `${otherStyles} of its ${kinds} chose for another prompt style than the one it scores with, and are not offered. `
            : ""}
          {runs.more
            ? `The newest ${SOURCE_RUNS_SHOWN} runs${fusion ? " of each kind" : ""} are read.`
            : ""}
        </p>
      ) : null}
    </div>
  );
}

/**
 * The version's source: the picker for research members once a model is
 * named, where the numbers come from, and why the API refused the run.
 */
export function PolicySourceField({
  canResearch,
  model,
  style,
  fusion = false,
  source,
  error,
  onFill,
}: {
  /** Whether the member manages research (`research.manage`): only then is the picker offered. */
  canResearch: boolean;
  /** The model the version names; a version from a run names the run's model. */
  model: NamedModel | undefined;
  /** The prompt style the model scores with, if the page read the model. */
  style: string | undefined;
  /**
   * Whether fusion runs are offered: only a windowed campaign reads how a
   * window's channels are fused, so only its versions take a fusion run's
   * weights or learned numbers.
   */
  fusion?: boolean;
  source: PolicySource;
  /** Why the API refused the run (`policy_run_mismatch`), in the screen's words. */
  error: string | null;
  onFill: (fill: SourceFill) => void;
}) {
  return (
    <FieldSet
      className="gap-2 sm:col-span-3"
      data-invalid={error ? true : undefined}
      data-testid="policy-source"
    >
      <FieldLegend variant="label">Fill from a run</FieldLegend>
      {canResearch && model ? (
        <SourcePicker
          key={model.id}
          model={model}
          style={style}
          fusion={fusion}
          onFill={onFill}
        />
      ) : null}
      {canResearch && !model ? (
        <p className="text-sm text-muted-foreground">
          Name a model to fill from its{" "}
          {fusion ? "threshold or fusion runs" : "threshold runs"}: a version
          from a run names the run&apos;s model.
        </p>
      ) : null}
      {/* A live region: "Fill the numbers" and an edit that clears the run change it. */}
      <FieldDescription role="status" data-testid="policy-source-status">
        <SourceStatus source={source} linked={canResearch} />
      </FieldDescription>
      {error ? (
        <FieldError data-testid="policy-source-refused">{error}</FieldError>
      ) : null}
    </FieldSet>
  );
}
