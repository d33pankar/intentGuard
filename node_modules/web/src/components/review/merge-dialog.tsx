"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { customersMergeMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Textarea } from "@/components/ui/textarea";
import { fieldMessages, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { MERGE_NOTE_MAX_CHARS, NOTE_WARNING } from "@/lib/reviews";

const schema = z.object({
  note: z
    .string()
    .trim()
    .max(
      MERGE_NOTE_MAX_CHARS,
      `A note is at most ${MERGE_NOTE_MAX_CHARS.toLocaleString("en")} characters`,
    ),
});

type Values = z.input<typeof schema>;
type Parsed = z.output<typeof schema>;

/**
 * Merge one candidate of a conflict resolved as the same customer into the
 * survivor its verdict named (ADR-0022). Nothing moves: the merged
 * customer's calls, decisions and attempts stay where they are and resolve
 * to the survivor from then on, and Phase 2 has no unmerge, so the dialog
 * asks first. The API's refusals (409 `already_merged`,
 * `conflict_not_resolved`) are shown as it words them.
 */
export function MergeDialog({
  conflictId,
  survivorMid,
  mergedMid,
  onMerged,
}: {
  conflictId: string;
  survivorMid: string;
  mergedMid: string;
  onMerged: () => void;
}) {
  const queryClient = useQueryClient();
  const noteId = useId();
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const form = useForm<Values, unknown, Parsed>({
    resolver: zodResolver(schema),
    defaultValues: { note: "" },
  });
  const merge = useMutation({
    ...customersMergeMutation(),
    onSuccess: () => {
      setOpen(false);
      // The conflict's page is among what a merge leaves stale: it reads the
      // candidates again and shows the merged one under the survivor.
      invalidateAfter(queryClient, "customersMerged");
      onMerged();
    },
    onError: (error) => {
      const fields = fieldMessages(error);
      if (fields.note) {
        form.setError("note", { message: fields.note });
      } else {
        setNotice(problemMessage(error));
      }
    },
  });
  const { errors } = form.formState;
  const title = `Merge ${mergedMid} into ${survivorMid}`;

  const onOpenChange = (next: boolean) => {
    if (next) {
      form.reset({ note: "" });
      setNotice(null);
      merge.reset();
    }
    setOpen(next);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger render={<Button size="sm" />}>{title}</DialogTrigger>
      <DialogContent className="sm:max-w-md" data-testid="merge-dialog">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            Nothing moves: {mergedMid}&apos;s calls, decisions and contact
            attempts stay where they are and show under {survivorMid} from now
            on, and its phone numbers and emails resolve to {survivorMid}. A
            merge cannot be undone here.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={form.handleSubmit((values) => {
            setNotice(null);
            merge.mutate({
              path: { mid: survivorMid },
              body: {
                merged_mid: mergedMid,
                conflict_id: conflictId,
                note: values.note,
              },
            });
          })}
          noValidate
          className="grid gap-4"
        >
          <Field data-invalid={errors.note ? true : undefined}>
            <FieldLabel htmlFor={noteId}>Note (optional)</FieldLabel>
            <Textarea
              id={noteId}
              rows={3}
              {...form.register("note")}
              aria-invalid={errors.note ? true : undefined}
            />
            <FieldDescription>{NOTE_WARNING}</FieldDescription>
            {errors.note ? (
              <FieldError>{errors.note.message}</FieldError>
            ) : null}
          </Field>
          <output
            className="min-h-4 text-sm text-destructive"
            data-testid="merge-notice"
          >
            {notice}
          </output>
          <DialogFooter>
            <DialogClose render={<Button type="button" variant="outline" />}>
              Cancel
            </DialogClose>
            <Button type="submit" disabled={merge.isPending}>
              {merge.isPending ? "Merging…" : "Merge"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
