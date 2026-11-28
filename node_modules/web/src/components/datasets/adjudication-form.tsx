"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { adjudicationsCreateMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import {
  EMPTY_READING,
  READING_FIELDS,
  ReadingFields,
  type ReadingParsed,
  type ReadingValues,
  readingSchema,
} from "@/components/datasets/reading-fields";
import { Button } from "@/components/ui/button";
import { fieldMessages, problemCode, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { scenariosFor } from "@/lib/datasets/vocabulary";

/** Refusals that mean the item changed under the adjudicator: the page reads it again. */
const CHANGED: Readonly<Record<string, string>> = {
  not_disputed:
    "This item is no longer disputed: someone settled it first. The page shows it as it is now.",
  item_unavailable:
    "This item's text was removed by retention, so it can no longer be settled.",
  case_changed:
    "This case changed while you read it: the page shows its texts as they are now. Read them again before you settle it.",
};

/**
 * Settle a disputed item (ADR-0029): the final label (keys 1 to 3), and a
 * scenario, a style and a note. A scenario or style left blank keeps the one
 * both annotators gave; where they differ, it stays blank.
 *
 * Settled, or refused because someone else's write changed the item, the
 * form tells the page (`onSettled`, `onChanged`) and reads again what that
 * write left stale, the item included: the page then shows the outcome in
 * the form's place. A field the API names is marked; anything else is said
 * under the button.
 */
export function AdjudicationForm({
  taskId,
  itemId,
  kind = "communication",
  textsDigest,
  onSettled,
  onChanged,
}: {
  taskId: string;
  itemId: string;
  /** The item's kind: a case's scenarios are `wts-multichannel`'s (slice 4.9). */
  kind?: string;
  /** A case's `texts_digest` as it was read (slice 4.9); 409 `case_changed` once it moved. */
  textsDigest?: string;
  onSettled: () => void;
  /** The item changed under the adjudicator: why the form went. */
  onChanged: (notice: string) => void;
}) {
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const form = useForm<ReadingValues, unknown, ReadingParsed>({
    resolver: zodResolver(readingSchema),
    defaultValues: EMPTY_READING,
  });
  const settle = useMutation({
    ...adjudicationsCreateMutation(),
    onSuccess: () => {
      onSettled();
      return invalidateAfter(queryClient, "annotationAdjudicated");
    },
    onError: (error) => {
      const code = problemCode(error);
      if (code !== null && Object.hasOwn(CHANGED, code)) {
        onChanged(CHANGED[code]);
        return invalidateAfter(queryClient, "annotationAdjudicated");
      }
      const fields = fieldMessages(error);
      const named = READING_FIELDS.filter((name) => fields[name]);
      for (const name of named) {
        form.setError(name, { message: fields[name] });
      }
      if (named.length === 0) {
        setNotice(problemMessage(error));
      }
    },
  });

  return (
    <form
      onSubmit={form.handleSubmit((values) => {
        setNotice(null);
        settle.mutate({
          path: { task_id: taskId, item_id: itemId },
          body: {
            label: values.label,
            scenario: values.scenario,
            style: values.style,
            note: values.note,
            ...(textsDigest === undefined ? {} : { texts_digest: textsDigest }),
          },
        });
      })}
      noValidate
      className="grid gap-4"
      data-testid="adjudication-form"
    >
      <ReadingFields
        form={form}
        disabled={settle.isPending}
        legend="Final label"
        scenarios={scenariosFor(kind)}
        withStyle={kind !== "case"}
      />
      <p className="text-xs text-muted-foreground">
        {kind === "case"
          ? "A scenario left as not set keeps the one both annotators gave; where they differ, it stays blank."
          : "A scenario or style left as not set keeps the one both annotators gave; where they differ, it stays blank."}
      </p>
      <div className="flex flex-wrap items-center gap-4">
        <Button type="submit" disabled={settle.isPending}>
          {settle.isPending ? "Recording…" : "Record final label"}
        </Button>
        <output
          className="text-sm text-destructive"
          data-testid="adjudication-form-notice"
        >
          {notice}
        </output>
      </div>
    </form>
  );
}
