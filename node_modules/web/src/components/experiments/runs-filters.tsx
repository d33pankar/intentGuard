"use client";

import { useId } from "react";
import { Label } from "@/components/ui/label";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { splitName } from "@/lib/datasets/versions";
import {
  RUN_KINDS,
  RUN_PURPOSES,
  RUN_SPLITS,
  runKindLabel,
  runPurposeLabel,
} from "@/lib/experiments/vocabulary";

/*
 * The filters of the runs list. Kind, split, purpose and model narrow what
 * the API lists; the dataset narrows the runs the page has read, since the
 * API takes no dataset filter.
 */

/** What the list is narrowed to; '' is any. */
export interface RunFilters {
  kind: string;
  split: string;
  purpose: string;
  model: string;
  dataset: string;
}

export const NO_FILTERS: RunFilters = {
  kind: "",
  split: "",
  purpose: "",
  model: "",
  dataset: "",
};

export function hasFilters(filters: RunFilters): boolean {
  return Object.values(filters).some((value) => value !== "");
}

interface Choice {
  value: string;
  label: string;
}

function FilterSelect({
  label,
  any,
  value,
  choices,
  onChange,
}: {
  label: string;
  any: string;
  value: string;
  choices: readonly Choice[];
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <NativeSelect
        id={id}
        className="w-full"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        <NativeSelectOption value="">{any}</NativeSelectOption>
        {choices.map((choice) => (
          <NativeSelectOption key={choice.value} value={choice.value}>
            {choice.label}
          </NativeSelectOption>
        ))}
      </NativeSelect>
    </div>
  );
}

const KIND_CHOICES = RUN_KINDS.map((kind) => ({
  value: kind,
  label: runKindLabel(kind),
}));
const SPLIT_CHOICES = RUN_SPLITS.map((split) => ({
  value: split,
  label: splitName(split),
}));
const PURPOSE_CHOICES = RUN_PURPOSES.map((purpose) => ({
  value: purpose,
  label: runPurposeLabel(purpose),
}));

/** Each name once, sorted, as a select's choices. */
function namesOf(names: readonly string[]): Choice[] {
  return [...new Set(names)]
    .sort((a, b) => a.localeCompare(b))
    .map((name) => ({ value: name, label: name }));
}

export function RunsFilters({
  filters,
  models,
  datasets,
  onChange,
}: {
  filters: RunFilters;
  /** The model names the organization may read: the built-ins' and its own. */
  models: readonly string[];
  /** The dataset names it may read: the project's and its own. */
  datasets: readonly string[];
  onChange: (filters: RunFilters) => void;
}) {
  const set = (key: keyof RunFilters) => (value: string) =>
    onChange({ ...filters, [key]: value });
  return (
    <div
      className="grid gap-3 sm:grid-cols-3 lg:grid-cols-5"
      data-testid="runs-filters"
    >
      <FilterSelect
        label="Kind"
        any="Any kind"
        value={filters.kind}
        choices={KIND_CHOICES}
        onChange={set("kind")}
      />
      <FilterSelect
        label="Split"
        any="Any split"
        value={filters.split}
        choices={SPLIT_CHOICES}
        onChange={set("split")}
      />
      <FilterSelect
        label="Purpose"
        any="Any purpose"
        value={filters.purpose}
        choices={PURPOSE_CHOICES}
        onChange={set("purpose")}
      />
      <FilterSelect
        label="Model"
        any="Any model"
        value={filters.model}
        choices={namesOf(
          filters.model ? [...models, filters.model] : [...models],
        )}
        onChange={set("model")}
      />
      <FilterSelect
        label="Dataset"
        any="Any dataset"
        value={filters.dataset}
        choices={namesOf(
          filters.dataset ? [...datasets, filters.dataset] : [...datasets],
        )}
        onChange={set("dataset")}
      />
    </div>
  );
}
