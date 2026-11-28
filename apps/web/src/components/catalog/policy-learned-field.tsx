import type { PolicyOut } from "@intentguard/api-client";
import {
  LEARNED_FORMULA,
  LearnedCoefficients,
} from "@/components/experiments/learned-coefficients";
import {
  FieldDescription,
  FieldError,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { isRecord } from "@/lib/datasets/json";
import { readLearned } from "@/lib/experiments/fusion";

/*
 * A learned fusion's numbers in the policy form (slice 4.9): read-only, and
 * never typed. They come with the current version (its `config.learned`)
 * or from a fusion run's fit ("Fill from a run"), and a version posts them
 * as they came, in `config.learned`: never rebuilt from `PolicyOut.learned`,
 * whose `schema_version` the posted block calls `schema`.
 */

/** A learned block as a version posts it, in `config.learned`. */
export type LearnedBlock = Record<string, unknown>;

/**
 * The current version's learned block, verbatim, when the API read valid
 * numbers in it (`learned` non-null); null otherwise, as for a version
 * stored with `learned` before 4.9, which fuses as average.
 */
export function storedLearned(
  current: PolicyOut | undefined,
): LearnedBlock | null {
  const block = current?.config.learned;
  return current?.learned && isRecord(block) ? block : null;
}

/**
 * The `config` a version posts: the current version's verbatim, unless the
 * version fuses by learned numbers filled in this form, which replace its
 * `learned` and nothing else.
 */
export function configBody(
  current: PolicyOut | undefined,
  fusion: string,
  learned: LearnedBlock | null,
): Record<string, unknown> {
  const stored = current?.config ?? {};
  if (fusion !== "learned" || learned === null || stored.learned === learned) {
    return stored;
  }
  return { ...stored, learned };
}

/** The learned numbers the version fuses by, read-only, with the API's refusal of them. */
export function PolicyLearnedNumbers({
  block,
  linkRuns,
  error,
}: {
  block: LearnedBlock;
  /** Whether the member reads research runs: the fitting run is a link. */
  linkRuns: boolean;
  /** The API's refusal of the numbers (`learned_config_invalid`), if any. */
  error?: string;
}) {
  const numbers = readLearned(block);
  return (
    <FieldSet
      className="gap-2"
      data-invalid={error ? true : undefined}
      data-testid="policy-learned"
    >
      <FieldLegend variant="label">Learned numbers</FieldLegend>
      {numbers ? (
        <LearnedCoefficients
          numbers={numbers}
          linkRuns={linkRuns}
          testId="policy-learned-numbers"
        />
      ) : (
        <p className="text-sm text-muted-foreground">
          The numbers cannot be shown; the version sends them as they are
          stored.
        </p>
      )}
      <FieldDescription>
        {LEARNED_FORMULA} They are read-only: a fusion run fits them, and Fill
        from a run puts them here.
      </FieldDescription>
      {error ? <FieldError role="alert">{error}</FieldError> : null}
    </FieldSet>
  );
}
