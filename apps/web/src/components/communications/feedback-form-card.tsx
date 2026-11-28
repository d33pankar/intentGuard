"use client";

import { Plus, X } from "lucide-react";
import { useEffect, useId, useRef } from "react";
import { type UseFormReturn, useFieldArray } from "react-hook-form";
import {
  EMPTY_ROW,
  type IngestParsed,
  type IngestValues,
  MAX_FORM_ANSWERS,
  MAX_RATING_SCALE,
} from "@/components/communications/ingest-values";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";

/**
 * A feedback form's submission (ADR-0034): a rating on its scale, question
 * and answer rows, and a comment. Each answer and the comment are scored as
 * the customer's words, the questions as ours; the rating is stored as a
 * number and never scored, so a form needs words.
 */
export function FeedbackFormCard({
  form,
}: {
  form: UseFormReturn<IngestValues, unknown, IngestParsed>;
}) {
  const ids = { rating: useId(), scale: useId(), comment: useId() };
  const rows = useFieldArray({ control: form.control, name: "answers" });
  // The question focus moves to once a removed row is gone from the page.
  const focusAfterRemove = useRef<number | null>(null);
  const { setFocus } = form;
  useEffect(() => {
    if (focusAfterRemove.current !== null && rows.fields.length > 0) {
      const row = Math.min(focusAfterRemove.current, rows.fields.length - 1);
      focusAfterRemove.current = null;
      setFocus(`answers.${row}.question`);
    }
  }, [rows.fields, setFocus]);
  const remove = (index: number) => {
    focusAfterRemove.current = index;
    rows.remove(index);
  };
  const { errors } = form.formState;
  return (
    <Card data-testid="ingest-form-channel">
      <CardHeader>
        <CardTitle>Feedback form</CardTitle>
        <CardDescription>
          What the customer submitted on a feedback form. Only their words are
          scored: each answer and the comment, with the questions as ours. The
          rating is stored as a number beside them and never scored, so a rating
          alone cannot be submitted.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field data-invalid={errors.rating ? true : undefined}>
            <FieldLabel htmlFor={ids.rating}>Rating</FieldLabel>
            <Input
              id={ids.rating}
              type="number"
              inputMode="numeric"
              min={0}
              placeholder="4"
              aria-invalid={errors.rating ? true : undefined}
              {...form.register("rating")}
            />
            <FieldDescription>Optional; stored, not scored.</FieldDescription>
            {errors.rating ? (
              <FieldError role="alert">{errors.rating.message}</FieldError>
            ) : null}
          </Field>
          <Field data-invalid={errors.max_rating ? true : undefined}>
            <FieldLabel htmlFor={ids.scale}>Out of</FieldLabel>
            <Input
              id={ids.scale}
              type="number"
              inputMode="numeric"
              min={1}
              max={MAX_RATING_SCALE}
              aria-invalid={errors.max_rating ? true : undefined}
              {...form.register("max_rating")}
            />
            <FieldDescription>
              The rating&apos;s scale, up to {MAX_RATING_SCALE}.
            </FieldDescription>
            {errors.max_rating ? (
              <FieldError role="alert">{errors.max_rating.message}</FieldError>
            ) : null}
          </Field>
        </div>

        <fieldset className="space-y-3" data-testid="form-answers">
          <legend className="mb-2 text-sm font-medium">
            Questions and answers
          </legend>
          {rows.fields.map((row, index) => (
            <AnswerRowFields
              key={row.id}
              form={form}
              index={index}
              onRemove={rows.fields.length > 1 ? () => remove(index) : null}
            />
          ))}
          <div className="flex items-center gap-3">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={rows.fields.length >= MAX_FORM_ANSWERS}
              onClick={() => rows.append({ ...EMPTY_ROW })}
            >
              <Plus data-icon="inline-start" />
              Add a question
            </Button>
            <span className="text-xs text-muted-foreground">
              {rows.fields.length} of {MAX_FORM_ANSWERS}
            </span>
          </div>
        </fieldset>

        <Field data-invalid={errors.comment ? true : undefined}>
          <FieldLabel htmlFor={ids.comment}>Comment</FieldLabel>
          <Textarea
            id={ids.comment}
            rows={4}
            aria-invalid={errors.comment ? true : undefined}
            {...form.register("comment")}
          />
          <FieldDescription>
            Anything else the customer wrote, up to 20,000 characters; scored as
            their words.
          </FieldDescription>
          {errors.comment ? (
            <FieldError role="alert">{errors.comment.message}</FieldError>
          ) : null}
        </Field>
      </CardContent>
    </Card>
  );
}

/** One question and its answer; a row may be removed while another remains. */
function AnswerRowFields({
  form,
  index,
  onRemove,
}: {
  form: UseFormReturn<IngestValues, unknown, IngestParsed>;
  index: number;
  onRemove: (() => void) | null;
}) {
  const ids = { question: useId(), answer: useId() };
  const error = form.formState.errors.answers?.[index];
  const n = index + 1;
  return (
    <div
      className="grid gap-3 rounded-md border p-3 sm:grid-cols-[1fr_1fr_auto]"
      data-testid="form-answer-row"
    >
      <Field data-invalid={error?.question ? true : undefined}>
        <FieldLabel htmlFor={ids.question}>Question {n}</FieldLabel>
        <Input
          id={ids.question}
          placeholder="How was the call?"
          aria-invalid={error?.question ? true : undefined}
          {...form.register(`answers.${index}.question`)}
        />
        {error?.question ? (
          <FieldError role="alert">{error.question.message}</FieldError>
        ) : null}
      </Field>
      <Field data-invalid={error?.answer ? true : undefined}>
        <FieldLabel htmlFor={ids.answer}>Answer {n}</FieldLabel>
        <Textarea
          id={ids.answer}
          rows={2}
          aria-invalid={error?.answer ? true : undefined}
          {...form.register(`answers.${index}.answer`)}
        />
        {error?.answer ? (
          <FieldError role="alert">{error.answer.message}</FieldError>
        ) : null}
      </Field>
      <div className="flex items-start sm:pt-6">
        {onRemove ? (
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label={`Remove question ${n}`}
            onClick={onRemove}
          >
            <X />
          </Button>
        ) : null}
      </div>
    </div>
  );
}
