import type {
  AssessmentOut,
  CommunicationFullOut,
} from "@intentguard/api-client";
import Link from "next/link";
import { EvidenceView } from "@/components/communications/evidence-view";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  attachmentsText,
  quotedLinesText,
  ratingText,
  textCardTitle,
} from "@/lib/communications";
import { formatDate } from "@/lib/format";
import { modelHref, modelName } from "@/lib/models";

/*
 * The cards that show what a communication said and what the model made of
 * it: on the communication's page and on a review queue item's page.
 */

/** What the model saw and said: label, score, model, scope and latency. */
export function AssessmentCard({
  assessment,
}: {
  assessment: AssessmentOut | null;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Assessment</CardTitle>
        <CardDescription>What the model saw and said.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        {assessment ? (
          <dl className="grid grid-cols-[8rem_1fr] gap-y-1">
            <dt className="text-muted-foreground">Label</dt>
            <dd>
              <Badge variant="secondary" data-testid="assessment-label">
                {assessment.label}
              </Badge>
            </dd>
            <dt className="text-muted-foreground">Score</dt>
            <dd>
              <span className="inline-block w-40 align-middle">
                <span className="block h-2 rounded bg-muted">
                  <span
                    className="block h-2 rounded bg-primary"
                    style={{
                      width: `${Math.round(assessment.score * 100)}%`,
                    }}
                  />
                </span>
              </span>{" "}
              {assessment.score.toFixed(2)}
            </dd>
            {assessment.calibrated_score === null ? null : (
              <>
                <dt className="text-muted-foreground">Calibrated</dt>
                <dd data-testid="assessment-calibrated-score">
                  {assessment.calibrated_score.toFixed(2)}
                  <span className="text-muted-foreground">
                    {" "}
                    · the model&apos;s calibration applied to its score
                  </span>
                </dd>
              </>
            )}
            <dt className="text-muted-foreground">Model</dt>
            <dd data-testid="assessment-model">
              {/* The version that scored, named in full (ADR-0030). */}
              <Link
                className="font-mono text-xs hover:underline"
                href={modelHref(assessment.model_version.id)}
              >
                {modelName(assessment.model_version)}
              </Link>
              {assessment.prompt_style ? ` · ${assessment.prompt_style}` : ""}
            </dd>
            <dt className="text-muted-foreground">Scope</dt>
            <dd>
              {assessment.scored_scope === "customer"
                ? "the customer's words only"
                : "the whole text"}
            </dd>
            <dt className="text-muted-foreground">Latency</dt>
            <dd>{assessment.latency_ms} ms</dd>
          </dl>
        ) : (
          <p className="text-muted-foreground">No assessment yet.</p>
        )}
      </CardContent>
    </Card>
  );
}

/** The verdict's grounds, quoted from the text until retention removes the quotes. */
export function EvidenceCard({ assessment }: { assessment: AssessmentOut }) {
  const redacted = assessment.evidence.redacted === true;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Evidence</CardTitle>
        <CardDescription>
          {redacted
            ? "Grounded in the text; cues name who said what."
            : "Grounded in the text; cues quote who said what."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <EvidenceView evidence={assessment.evidence} />
      </CardContent>
    </Card>
  );
}

/** The fields of a communication the transcript card shows. */
export type StoredTranscript = Pick<
  CommunicationFullOut,
  | "channel"
  | "has_text"
  | "text"
  | "text_chars"
  | "source"
  | "text_purged_at"
  | "masked"
  | "form_rating"
  | "form_max_rating"
  | "email_attachments"
  | "email_quoted_lines"
>;

/**
 * Where the transcript was: the retention purge removed its text, on the day
 * it records (ADR-0024). Older rows without that day say only that it is gone.
 */
export function PurgedNotice({ purgedAt }: { purgedAt: string | null }) {
  return (
    <p
      className="rounded-md border border-dashed bg-muted/40 p-3 text-sm text-muted-foreground"
      data-testid="transcript-purged"
    >
      Text removed by retention
      {purgedAt ? (
        <>
          {" on "}
          <time dateTime={purgedAt}>{formatDate(purgedAt)}</time>
        </>
      ) : null}
      .
    </p>
  );
}

/**
 * What a form or an email keeps beside its text (ADR-0034): a form's rating,
 * a number never scored; an email's attachments, counted on receipt and
 * never read or stored, and the quoted lines left out of its reply, counted
 * and never stored. Null on other channels.
 */
function ChannelFacts({ communication }: { communication: StoredTranscript }) {
  const rating = ratingText(
    communication.form_rating,
    communication.form_max_rating,
  );
  if (communication.channel === "form" && rating !== null) {
    return (
      <p data-testid="form-rating">
        Rating {rating} · stored as a number, not scored
      </p>
    );
  }
  if (communication.channel !== "email") {
    return null;
  }
  const attachments = communication.email_attachments;
  const quoted = communication.email_quoted_lines;
  return (
    <>
      {quoted === null ? null : (
        <p data-testid="email-quoted-lines">{quotedLinesText(quoted)}</p>
      )}
      {attachments === null ? null : (
        <p data-testid="email-attachments">
          {attachmentsText(attachments)}
          {attachments > 0 ? " · counted, never read or stored" : ""}
        </p>
      )}
    </>
  );
}

/**
 * The text as stored, titled by its channel ("Call transcript", "Email
 * reply", "Feedback form"), or the notice that retention removed it. Text
 * received while the organization masked identifiers carries a badge: its
 * phones and emails were stored as `[phone]` and `[email]`.
 */
export function TranscriptCard({
  communication,
}: {
  communication: StoredTranscript;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle
          className="flex flex-wrap items-center gap-2"
          data-testid="text-card-title"
        >
          {textCardTitle(communication.channel)}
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
          <p>
            {communication.has_text
              ? `${communication.text_chars} characters · submitted via ${communication.source}`
              : `Submitted via ${communication.source}; the hash, the assessments and the decisions remain.`}
          </p>
          <ChannelFacts communication={communication} />
          {communication.masked ? (
            <p>
              Phones and emails were replaced with [phone] and [email] on
              receipt.
            </p>
          ) : null}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {!communication.has_text ? (
          <PurgedNotice purgedAt={communication.text_purged_at} />
        ) : communication.text ? (
          <pre
            className="max-h-96 overflow-auto whitespace-pre-wrap rounded-md bg-muted/40 p-3 font-mono text-xs"
            data-testid="transcript"
          >
            {communication.text}
          </pre>
        ) : null}
      </CardContent>
    </Card>
  );
}
