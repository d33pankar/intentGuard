import type { AnnotatedTextOut } from "@intentguard/api-client";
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
import { formatCommunicationTime } from "@/lib/format";

/**
 * The text a person reads to label it, as the review page shows a
 * transcript: the text alone, with its channel and its day. Annotation is
 * blind (ADR-0029): the card shows what the annotate endpoints return and
 * nothing else, so no model output, no customer and no link to the
 * communication's page, which would show both.
 *
 * The day is read in UTC, where a communication dated without a time is
 * stored; the payload does not say which kind it is, and the day is all a
 * reading needs.
 */
export function AnnotationTextCard({
  communication,
  position,
  total,
}: {
  communication: AnnotatedTextOut;
  /** The item's place in its task, and the task's size, when known. */
  position: number;
  total?: number;
}) {
  const text = communication.has_text ? communication.text : null;
  const details = [
    channelName(communication.channel),
    formatCommunicationTime({
      event_time: communication.event_time,
      event_date_only: true,
    }),
    text === null ? null : `${text.length.toLocaleString("en")} characters`,
  ].filter(Boolean);
  return (
    <Card data-testid="annotation-text-card">
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          <span data-testid="annotation-position">
            {total
              ? `Item ${position} of ${total.toLocaleString("en")}`
              : `Item ${position}`}
          </span>
          {communication.masked ? (
            <Badge
              variant="outline"
              className="text-muted-foreground"
              data-testid="transcript-masked"
            >
              Identifiers masked
            </Badge>
          ) : null}
        </CardTitle>
        <CardDescription>
          <p>{details.join(" · ")}</p>
          {communication.masked ? (
            <p>
              Phones and emails were replaced with [phone] and [email] on
              receipt.
            </p>
          ) : null}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {text === null ? (
          <PurgedNotice purgedAt={null} />
        ) : (
          <pre
            className="max-h-[28rem] overflow-auto whitespace-pre-wrap rounded-md bg-muted/40 p-3 font-mono text-xs"
            data-testid="annotation-text"
          >
            {text}
          </pre>
        )}
      </CardContent>
    </Card>
  );
}
