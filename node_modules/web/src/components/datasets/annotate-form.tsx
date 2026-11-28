"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { annotationsCreateMutation } from "@intentguard/api-client";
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
import { fieldMessages, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { moveOnAfter } from "@/lib/datasets/tasks";
import { scenariosFor } from "@/lib/datasets/vocabulary";

/**
 * One person's reading of one item: a label (keys 1 to 3), and optionally a
 * scenario, a style and a note. "Save and next" records it; the button stays
 * busy until the next item is read, which `annotationRecorded` marks stale,
 * so the item never changes under a half-made reading. The form is keyed by
 * its item, so the next item starts blank.
 *
 * A refusal that only means "move on" (the item was read twice meanwhile,
 * the text was purged, the task closed, a case changed while it was read)
 * goes to `onMoveOn`, and what the write behind it left stale is read
 * again, the next item included; a field
 * the API names is marked; anything else is said under the button.
 */
export function AnnotateForm({
  taskId,
  itemId,
  kind = "communication",
  textsDigest,
  onSaved,
  onMoveOn,
  focusLabel = false,
}: {
  taskId: string;
  itemId: string;
  /** The item's kind: a case's scenarios are `wts-multichannel`'s (slice 4.9). */
  kind?: string;
  /**
   * A case's `texts_digest` as it was read (slice 4.9): the reading names
   * the texts it was given, and a case that changed since is refused (409
   * `case_changed`), so it is read again. None for a communication.
   */
  textsDigest?: string;
  /** The reading was recorded; the next item is on its way. */
  onSaved: () => void;
  /** The API refused the reading in a way that asks for the next item: why. */
  onMoveOn: (notice: string) => void;
  /** Focus the label group when the form mounts: it replaced a saved item's. */
  focusLabel?: boolean;
}) {
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const form = useForm<ReadingValues, unknown, ReadingParsed>({
    resolver: zodResolver(readingSchema),
    defaultValues: EMPTY_READING,
  });
  const record = useMutation({
    ...annotationsCreateMutation(),
    onSuccess: () => {
      onSaved();
      // Awaited: the mutation stays pending until the next item has been read.
      return invalidateAfter(queryClient, "annotationRecorded");
    },
    onError: (error) => {
      const moveOn = moveOnAfter(error);
      if (moveOn) {
        onMoveOn(moveOn.notice);
        return invalidateAfter(queryClient, moveOn.stale);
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
        record.mutate({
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
      data-testid="annotate-form"
    >
      <ReadingFields
        form={form}
        disabled={record.isPending}
        focusLabel={focusLabel}
        scenarios={scenariosFor(kind)}
        withStyle={kind !== "case"}
      />
      <div className="flex flex-wrap items-center gap-4">
        <Button type="submit" disabled={record.isPending}>
          {record.isPending ? "Saving…" : "Save and next"}
        </Button>
        <output
          className="text-sm text-destructive"
          data-testid="annotate-form-notice"
        >
          {notice}
        </output>
      </div>
    </form>
  );
}
