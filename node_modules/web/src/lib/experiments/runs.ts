import type {
  ExperimentRunDetailOut,
  ExperimentRunOut,
} from "@intentguard/api-client";
import { count, isRecord, text } from "@/lib/datasets/json";

/*
 * A research run as the screens read it (ADR-0028, ADR-0031): which
 * experiment it belongs to, what it scored with and on which data, and
 * whether it ran at all.
 */

/** The runs of one experiment (the runs' `name`), newest first. */
export interface ExperimentGroup<T> {
  name: string;
  runs: T[];
}

/**
 * Runs grouped by experiment, each group where its newest run falls: the
 * API lists runs newest first, so the groups are too, and so are the runs
 * inside each.
 */
export function groupByExperiment<T extends Pick<ExperimentRunOut, "name">>(
  runs: readonly T[],
): ExperimentGroup<T>[] {
  const groups = new Map<string, T[]>();
  for (const run of runs) {
    groups.set(run.name, [...(groups.get(run.name) ?? []), run]);
  }
  return [...groups].map(([name, grouped]) => ({ name, runs: grouped }));
}

/**
 * A train run the probe refused (ADR-0031): it was predicted over the
 * limit, so nothing was trained or scored. Its figures are the probe's
 * alone, so the list reads it as a train run with no item count.
 */
export function isNotRun(run: Pick<ExperimentRunOut, "kind" | "n">): boolean {
  return run.kind === "train" && run.n === null;
}

/** The probe's measurement of a configuration (`Probe.describe`). */
export interface ProbeFigures {
  steps: number | null;
  secondsPerStep: number | null;
  plannedSteps: number | null;
  predictedSeconds: number | null;
  limitSeconds: number | null;
}

function probeOf(value: unknown): ProbeFigures | null {
  if (!isRecord(value)) {
    return null;
  }
  return {
    steps: count(value.steps),
    secondsPerStep: count(value.seconds_per_step),
    plannedSteps: count(value.planned_steps),
    predictedSeconds: count(value.predicted_seconds),
    limitSeconds: count(value.limit_seconds),
  };
}

/**
 * A probe-refused train run's figures: its metrics hold only `not_run`,
 * the probe's measurement. Null for any run that ran.
 */
export function notRunProbe(
  run: Pick<ExperimentRunDetailOut, "kind" | "metrics">,
): ProbeFigures | null {
  const keys = Object.keys(run.metrics);
  if (run.kind !== "train" || keys.length !== 1 || keys[0] !== "not_run") {
    return null;
  }
  return probeOf(run.metrics.not_run);
}

/** The probe a train run that ran was timed with, kept in its artifacts. */
export function trainingProbe(
  run: Pick<ExperimentRunDetailOut, "artifacts">,
): ProbeFigures | null {
  return probeOf(run.artifacts.probe);
}

const MINUTE = 60;
const HOUR = 60 * MINUTE;

/** A span in seconds as people read it: "42 s", "26 min", "1.4 h". */
export function formatSeconds(seconds: number): string {
  if (seconds < 1.5 * MINUTE) {
    return `${Math.round(seconds)} s`;
  }
  if (seconds < 1.5 * HOUR) {
    return `${Math.round(seconds / MINUTE)} min`;
  }
  return `${(seconds / HOUR).toFixed(1)} h`;
}

/** What a refused probe predicted, in a phrase: "predicted 2.3 h, over the 30 min limit". */
export function notRunText(probe: ProbeFigures | null): string {
  if (probe?.predictedSeconds == null) {
    return "refused by the probe";
  }
  const limit =
    probe.limitSeconds === null
      ? ""
      : `, over the ${formatSeconds(probe.limitSeconds)} limit`;
  return `predicted ${formatSeconds(probe.predictedSeconds)}${limit}`;
}

/** The dataset a run read: the registered version it names, else its Phase 1 label. */
export function runDatasetName(
  run: Pick<ExperimentRunOut, "data_version" | "dataset">,
): string {
  return run.data_version?.dataset_name ?? run.dataset;
}

/** The dataset version a run read, as "wts-synthetic v1". */
export function runDataLabel(
  run: Pick<ExperimentRunOut, "data_version" | "dataset" | "dataset_version">,
): string {
  if (run.data_version) {
    return `${run.data_version.dataset_name} v${run.data_version.version}`;
  }
  const version = run.dataset_version.replace(/^v/i, "");
  return version ? `${run.dataset} v${version}` : run.dataset;
}

/** The model a run scored with: its name, version and prompt style. */
export function runModelLabel(
  run: Pick<ExperimentRunOut, "model_name" | "model_version" | "prompt_style">,
): string {
  const named = [run.model_name, run.model_version].filter(Boolean).join(" ");
  return run.prompt_style ? `${named} · ${run.prompt_style}` : named;
}

/** Shown for a provenance field the run did not record. */
export const NOT_RECORDED = "Not recorded";

/** A commit as the list shows it: its first twelve characters. */
export function shortCommit(commit: string): string {
  return commit ? commit.slice(0, 12) : NOT_RECORDED;
}

/** Whether the tree held changes when the run was recorded, in words. */
export function treeText(dirty: boolean | null): string {
  if (dirty === null) {
    return "tree state not recorded";
  }
  return dirty ? "uncommitted changes (dirty)" : "clean tree";
}

/**
 * The code fingerprint (ADR-0028): the git tree hash at HEAD of each folder
 * that defines a score (`scoring`, `domain`), by path.
 */
export function codeFingerprint(
  environment: Readonly<Record<string, unknown>>,
): [string, string][] {
  const fingerprint = environment.code_fingerprint;
  if (!isRecord(fingerprint)) {
    return [];
  }
  return Object.entries(fingerprint)
    .flatMap(([path, hash]): [string, string][] => {
      const value = text(hash);
      return value ? [[path, value]] : [];
    })
    .sort(([a], [b]) => a.localeCompare(b));
}

/** The training block of a train run's artifacts (ADR-0031): rung, items, steps, losses. */
export function trainingBlock(
  run: Pick<ExperimentRunDetailOut, "artifacts">,
): Record<string, unknown> | null {
  const block = run.artifacts.training;
  return isRecord(block) ? block : null;
}

/** The figure a list row shows for a run: its size and headline figures. */
export function runFiguresText(
  run: Pick<ExperimentRunOut, "n" | "accuracy" | "macro_f1">,
): string {
  const share = new Intl.NumberFormat("en", { maximumFractionDigits: 3 });
  const parts: string[] = [];
  if (run.n !== null) {
    parts.push(`n=${run.n}`);
  }
  if (run.accuracy !== null) {
    parts.push(`accuracy ${share.format(run.accuracy)}`);
  }
  if (run.macro_f1 !== null) {
    parts.push(`macro F1 ${share.format(run.macro_f1)}`);
  }
  return parts.length > 0 ? parts.join(" · ") : "—";
}
