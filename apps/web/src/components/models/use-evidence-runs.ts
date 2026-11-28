"use client";

import {
  type ExperimentRunOut,
  experimentRunsListOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import type { EvidenceChoices } from "@/components/models/evidence-field";

/** How many of a version's runs on each split the page reads, newest first. */
export const RUNS_PER_SPLIT = 100;

/** The splits whose evaluations are a promotion's evidence: never train. */
const SPLITS = ["val", "test"] as const;

/**
 * The version's recorded evaluations on val and on test, each split asked
 * of the API (`kind=eval`, `split=`), so the version's other runs can never
 * crowd them out: a promotion's evidence choices, and the labels its
 * history gives the runs a promotion named. Read only with `research.manage`
 * (`readable`); without it nothing is asked for.
 */
export function useEvidenceRuns(
  modelId: string,
  readable: boolean,
): { choices: EvidenceChoices; byId: ReadonlyMap<string, ExperimentRunOut> } {
  const val = useQuery({
    ...experimentRunsListOptions({
      query: {
        model_version_id: modelId,
        kind: "eval",
        split: SPLITS[0],
        limit: RUNS_PER_SPLIT,
      },
    }),
    enabled: readable,
  });
  const test = useQuery({
    ...experimentRunsListOptions({
      query: {
        model_version_id: modelId,
        kind: "eval",
        split: SPLITS[1],
        limit: RUNS_PER_SPLIT,
      },
    }),
    enabled: readable,
  });
  const valRuns = val.data?.data?.items;
  const testRuns = test.data?.data?.items;
  // Newest first, each run once: a run has one split, so this only guards.
  const runs = useMemo(
    () =>
      [
        ...new Map(
          [...(valRuns ?? []), ...(testRuns ?? [])].map((run) => [run.id, run]),
        ).values(),
      ].sort((a, b) => b.created_at.localeCompare(a.created_at)),
    [valRuns, testRuns],
  );
  const byId = useMemo(() => new Map(runs.map((run) => [run.id, run])), [runs]);
  return {
    choices: {
      readable,
      runs,
      pending: readable && (val.isPending || test.isPending),
      error: val.error ?? test.error,
      truncated: Boolean(
        val.data?.data?.next_cursor || test.data?.data?.next_cursor,
      ),
    },
    byId,
  };
}
