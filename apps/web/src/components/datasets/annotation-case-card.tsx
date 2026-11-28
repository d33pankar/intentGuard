import type {
  AnnotatedCaseOut,
  AnnotatedTextOut,
} from "@intentguard/api-client";
import { PurgedNotice } from "@/components/communications/communication-cards";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { channelName } from "@/lib/communications";
import { CASE_RULES } from "@/lib/datasets/vocabulary";
import { utcText, windowBoundsText, windowText } from "@/lib/windows";

/*
 * A case as a person reads it to label it (ADR-0029's addendum, slice 4.9):
 * one customer and one campaign in one window, read across the window's
 * communications in time order. Annotation is blind: the card shows what
 * the annotate endpoints return and nothing else, so each text's channel,
 * event time and words alone; no customer, no campaign, no link, no score,
 * no model's label and no decision. The person labels the case, not each
 * text.
 */

/** One text of the case: its place, channel and time, then its words or why they are gone. */
function CaseText({
  text,
  order,
}: {
  text: AnnotatedTextOut;
  /** Its place in the window's time order, from 1. */
  order: number;
}) {
  const words = text.has_text ? text.text : null;
  return (
    <li
      className="space-y-2"
      data-testid="case-text"
      data-channel={text.channel}
    >
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-medium tabular-nums">{order}.</span>
        <span className="font-medium" data-testid="case-text-channel">
          {channelName(text.channel)}
        </span>
        <time
          className="text-muted-foreground"
          dateTime={text.event_time}
          data-testid="case-text-time"
        >
          {utcText(text.event_time) ?? text.event_time}
        </time>
        {text.masked ? (
          <Badge
            variant="outline"
            className="text-muted-foreground"
            data-testid="case-text-masked"
          >
            Identifiers masked
          </Badge>
        ) : null}
      </p>
      {words === null ? (
        <PurgedNotice purgedAt={null} />
      ) : (
        <pre
          className="max-h-[20rem] overflow-auto whitespace-pre-wrap rounded-md bg-muted/40 p-3 font-mono text-xs"
          data-testid="case-text-words"
        >
          {words}
        </pre>
      )}
    </li>
  );
}

/**
 * The window's texts in time order, under the task's size and the window.
 * A case's `position` is a seeded place, not a count (cases are read in a
 * seed's order), so the card names none.
 */
export function AnnotationCaseCard({
  annotatedCase,
  total,
}: {
  annotatedCase: AnnotatedCaseOut;
  /** The task's size, when known. */
  total?: number;
}) {
  const { texts } = annotatedCase;
  const bounds = windowBoundsText(annotatedCase);
  const masked = texts.some((t) => t.masked);
  return (
    <Card data-testid="annotation-case-card">
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          <span data-testid="annotation-position">
            {total === undefined
              ? "Case"
              : total === 1
                ? "Case, the task's only one"
                : `Case, one of ${total.toLocaleString("en")}`}
          </span>
        </CardTitle>
        <CardDescription>
          <p data-testid="case-window">
            {windowText(annotatedCase)}
            {bounds ? ` (${bounds})` : ""}
          </p>
          <p>
            {texts.length === 1
              ? "One communication of this customer in this campaign's window."
              : `${texts.length.toLocaleString("en")} communications of this customer in this campaign's window, oldest first.`}{" "}
            Times are in UTC.
          </p>
          {masked ? (
            <p>
              Phones and emails were replaced with [phone] and [email] on
              receipt.
            </p>
          ) : null}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {texts.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            The window holds no communication any more.
          </p>
        ) : (
          <ol className="space-y-4" data-testid="case-texts">
            {texts.map((text, index) => (
              <CaseText
                // The payload holds no id: a text is its place in the window's order.
                key={`${index}-${text.event_time}`}
                text={text}
                order={index + 1}
              />
            ))}
          </ol>
        )}
      </CardContent>
    </Card>
  );
}

/**
 * The case label contract (`wts-case-rule-1`), beside the label: the case
 * gets one label, read across its texts, and the first rule that applies
 * decides.
 */
export function CaseRuleNote() {
  return (
    <div
      className="space-y-2 rounded-md border bg-muted/40 px-3 py-2 text-sm"
      data-testid="case-rule-note"
    >
      <p className="font-medium">Label the case, not each text</p>
      <p className="text-muted-foreground">
        Read every text as one customer&apos;s window, then give the case one
        label. The first rule that applies decides:
      </p>
      <ol className="list-decimal space-y-1 pl-5 text-muted-foreground">
        {CASE_RULES.map((rule) => (
          <li key={rule}>{rule}</li>
        ))}
      </ol>
      <p className="text-muted-foreground">
        A text&apos;s place in time never decides on its own: the last text is
        not the verdict.
      </p>
    </div>
  );
}
