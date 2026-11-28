"use client";

import type { AdjudicationOut, AnnotationOut } from "@intentguard/api-client";
import { useFocusOnMount } from "@/components/datasets/use-focus-on-mount";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  annotationLabelName,
  scenarioName,
  styleName,
} from "@/lib/datasets/vocabulary";
import { formatDate } from "@/lib/format";

/** One reading as an item's page lays it out: the label first, then the rest. */
function ReadingDetails({
  reading,
  who,
  role,
  at,
}: {
  reading: Pick<AnnotationOut, "label" | "scenario" | "style" | "note">;
  who: string;
  role: string;
  at: string;
}) {
  return (
    <div className="space-y-3 text-sm">
      <p
        className="text-xl font-semibold text-brand-navy"
        data-testid="reading-label"
      >
        {annotationLabelName(reading.label)}
      </p>
      <dl className="grid grid-cols-[5rem_minmax(0,1fr)] gap-x-4 gap-y-1">
        <dt className="text-muted-foreground">Scenario</dt>
        <dd>{scenarioName(reading.scenario)}</dd>
        <dt className="text-muted-foreground">Style</dt>
        <dd>{styleName(reading.style)}</dd>
        <dt className="text-muted-foreground">By</dt>
        <dd>
          {who} <span className="text-muted-foreground">({role})</span>
        </dd>
        <dt className="text-muted-foreground">When</dt>
        <dd>
          <time dateTime={at}>{formatDate(at)}</time>
        </dd>
      </dl>
      {reading.note ? (
        <p className="whitespace-pre-wrap rounded-md bg-muted/40 p-2 text-sm">
          {reading.note}
        </p>
      ) : null}
    </div>
  );
}

const READING_TITLES = ["First reading", "Second reading"];

/**
 * Both annotations, side by side, in the order they were recorded; or, while
 * the item waits for its second, the viewer's own, the only one shown.
 */
export function Readings({
  annotations,
  own = false,
}: {
  annotations: AnnotationOut[];
  own?: boolean;
}) {
  return (
    <div className="grid gap-6 md:grid-cols-2" data-testid="readings">
      {annotations.map((annotation, index) => (
        <Card key={annotation.id} data-testid="reading">
          <CardHeader>
            <CardTitle>
              {own ? "Your reading" : (READING_TITLES[index] ?? "Reading")}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ReadingDetails
              reading={annotation}
              who={annotation.annotator_display}
              role={annotation.annotator_role}
              at={annotation.created_at}
            />
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

/** The adjudication that settled the item; its title takes focus when it replaced the form. */
export function Settled({
  adjudication,
  focusOnMount = false,
}: {
  adjudication: AdjudicationOut;
  focusOnMount?: boolean;
}) {
  const title = useFocusOnMount<HTMLDivElement>(focusOnMount);
  return (
    <Card data-testid="adjudication-result">
      <CardHeader>
        <CardTitle ref={title} tabIndex={-1} className="outline-none">
          Final label
        </CardTitle>
        <CardDescription>
          The adjudication settled the dispute; the labelled example carries
          this reading.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ReadingDetails
          reading={adjudication}
          who={adjudication.adjudicator_display}
          role={adjudication.adjudicator_role}
          at={adjudication.created_at}
        />
      </CardContent>
    </Card>
  );
}
