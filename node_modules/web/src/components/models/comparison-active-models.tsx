"use client";

import type { ActiveModelOut } from "@intentguard/api-client";
import Link from "next/link";
import { useId } from "react";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { counted } from "@/lib/batches";
import { modelHref, modelName } from "@/lib/models";
import { promptStyleText } from "@/lib/shadow";

/*
 * The models that decided the calls a comparison covers (ADR-0032): a
 * campaign's calls may have been decided by more than one model, or one
 * model in more than one prompt style, and the comparison may be read
 * against one of them.
 */

/** A deciding model the comparison may be read against: its id, name and calls. */
export interface DecidingChoice {
  id: string;
  name: string;
  scored: number;
}

/**
 * The deciding models as the picker offers them: one per model version,
 * its styles' calls summed, most calls first (the API's order).
 */
export function decidingChoices(
  models: readonly ActiveModelOut[],
): DecidingChoice[] {
  const byId = new Map<string, DecidingChoice>();
  for (const active of models) {
    const seen = byId.get(active.model.id);
    byId.set(active.model.id, {
      id: active.model.id,
      name: modelName(active.model),
      scored: (seen?.scored ?? 0) + active.scored,
    });
  }
  return [...byId.values()];
}

/** The names of the deciding models, by version id, for the rows that carry only the id. */
export function decidingNames(
  models: readonly ActiveModelOut[],
): ReadonlyMap<string, string> {
  return new Map(models.map((a) => [a.model.id, modelName(a.model)]));
}

/**
 * Read the comparison against every deciding model, or one of them. The
 * choices come from the comparison against all of them, so they stay while
 * one is chosen; a choice the list no longer names stays offered.
 */
export function DecidingModelPicker({
  choices,
  value,
  onChange,
}: {
  choices: readonly DecidingChoice[];
  /** The chosen model's id; '' for every deciding model. */
  value: string;
  onChange: (id: string) => void;
}) {
  const id = useId();
  const listed = choices.some((choice) => choice.id === value);
  return (
    <Field className="sm:max-w-md">
      <FieldLabel htmlFor={id}>Deciding model</FieldLabel>
      <NativeSelect
        className="w-full"
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        <NativeSelectOption value="">Every deciding model</NativeSelectOption>
        {value && !listed ? (
          <NativeSelectOption value={value}>
            The chosen model
          </NativeSelectOption>
        ) : null}
        {choices.map((choice) => (
          <NativeSelectOption key={choice.id} value={choice.id}>
            {choice.name} · {counted(choice.scored, "call", "calls")}
          </NativeSelectOption>
        ))}
      </NativeSelect>
      <FieldDescription>
        More than one model decided these calls: read this model against all of
        them, or against one.
      </FieldDescription>
    </Field>
  );
}

/** Who decided the calls the comparison covers, in which style, and how many this model shadowed. */
export function ActiveModelsTable({
  models,
}: {
  models: readonly ActiveModelOut[];
}) {
  const heading = useId();
  if (models.length === 0) {
    return null;
  }
  return (
    <section
      className="space-y-2"
      aria-labelledby={heading}
      data-testid="comparison-active-models"
    >
      <h3 id={heading} className="text-sm font-medium">
        Deciding models
      </h3>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Model</TableHead>
            <TableHead>Prompt style</TableHead>
            <TableHead className="text-right">Decided</TableHead>
            <TableHead className="text-right">Shadowed</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {models.map((active) => (
            <TableRow
              key={`${active.model.id}:${active.prompt_style}`}
              data-testid="comparison-active-model"
            >
              <TableCell>
                <Link
                  className="font-mono text-xs hover:underline"
                  href={modelHref(active.model.id)}
                >
                  {modelName(active.model)}
                </Link>
              </TableCell>
              <TableCell>{promptStyleText(active.prompt_style)}</TableCell>
              <TableCell className="text-right tabular-nums">
                {active.scored.toLocaleString("en")}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {active.shadowed.toLocaleString("en")}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </section>
  );
}
