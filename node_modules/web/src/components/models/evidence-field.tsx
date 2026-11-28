"use client";

import type { ExperimentRunOut } from "@intentguard/api-client";
import { useId } from "react";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { formatDate } from "@/lib/format";
import { runLabel } from "@/lib/models";

/**
 * The runs a promotion may name, as the page read them: the version's
 * recorded evaluations on val and on test (`experiment_runs_list`, which
 * takes `research.manage`).
 */
export interface EvidenceChoices {
  /** Whether the member may read runs at all; without it none is offered. */
  readable: boolean;
  runs: readonly ExperimentRunOut[];
  pending: boolean;
  error: unknown;
  /** Whether a split held more runs than were read: the newest are offered. */
  truncated: boolean;
}

/** Why no run is offered, or null when some are (or are still being read). */
function emptyText(choices: EvidenceChoices): string | null {
  if (!choices.readable) {
    return "Your role cannot read experiment runs (research.manage), so no evidence can be chosen here: ask an owner or an admin to promote it.";
  }
  if (choices.pending || choices.error || choices.runs.length > 0) {
    return null;
  }
  return "No recorded val or test evaluation of this version yet: record one (manage.py eval or run_experiment) or import it, then promote.";
}

/**
 * The recorded val and test evaluations of a version, to check as a
 * promotion's evidence (ADR-0030): no promotion without a measurement.
 */
export function EvidenceField({
  choices,
  value,
  onChange,
  error,
  disabled,
}: {
  choices: EvidenceChoices;
  /** The checked runs' ids. */
  value: readonly string[];
  onChange: (ids: string[]) => void;
  error: string | undefined;
  disabled: boolean;
}) {
  const idPrefix = useId();
  const empty = emptyText(choices);
  return (
    <FieldSet
      className="gap-2"
      data-invalid={error ? true : undefined}
      data-testid="evidence-runs"
    >
      <FieldLegend variant="label">Evidence runs</FieldLegend>
      {choices.readable && choices.pending ? (
        <Skeleton className="h-6 w-full" />
      ) : null}
      {choices.readable && choices.error ? (
        <p className="text-sm text-destructive">
          {problemMessage(choices.error)}
        </p>
      ) : null}
      {empty ? <p className="text-sm text-muted-foreground">{empty}</p> : null}
      {choices.runs.map((run) => {
        const id = `${idPrefix}-${run.id}`;
        return (
          <Field key={run.id} orientation="horizontal">
            <Checkbox
              id={id}
              checked={value.includes(run.id)}
              disabled={disabled}
              onCheckedChange={(next) =>
                onChange(
                  next
                    ? [...value, run.id]
                    : value.filter((checked) => checked !== run.id),
                )
              }
            />
            <FieldLabel htmlFor={id} className="font-normal">
              {runLabel(run)}
              <span className="text-muted-foreground">
                {" "}
                · {formatDate(run.created_at)}
              </span>
            </FieldLabel>
          </Field>
        );
      })}
      <FieldDescription>
        Recorded evaluations of this version on val or test: no promotion
        without a measurement.
        {choices.truncated ? " The newest of each split are offered." : ""}
      </FieldDescription>
      {error ? <FieldError>{error}</FieldError> : null}
    </FieldSet>
  );
}
