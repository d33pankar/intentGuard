import type {
  AgainstPeopleOut,
  BreakdownOut,
  ComparisonOut,
  ConfusionCellOut,
  RateOut,
} from "@intentguard/api-client";
import { useId } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { counted } from "@/lib/batches";
import {
  decisionName,
  formatPValue,
  formatRate,
  isCostlyChange,
  LABELS,
  labelName,
  labelSourceName,
  labelSourceNote,
  MEASURED_SOURCE,
  rateCount,
  rateInterval,
  UNMEASURED_CAVEAT,
} from "@/lib/shadow";
import { cn } from "@/lib/utils";

/*
 * The figures of a shadowed model's comparison with the model that decided
 * (ADR-0032): counts and rates over a campaign's calls, never their text.
 * "Deciding model" is whichever model's assessment decided each call; "this
 * model" is the one the page is about, which shadowed them. A call this
 * model decided itself in the style is left out (`self_scored`), and a call
 * a guard decided (an opt-out, a bare reply) counts in the coverage and the
 * replay but not in the agreement, the confusion or the figures against
 * people, since a guard gives both models the same label (`guard_decided`).
 */

/** One cell of the confusion: the deciding model's label, and this model's. */
export interface ConfusionCell {
  active: string;
  candidate: string;
}

function Tile({
  name,
  value,
  detail,
  note,
  hint,
  testId,
}: {
  name: string;
  value: string;
  detail?: string;
  /** A count the figure leaves out, said beside it. */
  note?: string;
  hint: string;
  testId: string;
}) {
  return (
    <div className="rounded-lg border px-4 py-3" data-testid={testId}>
      <dt className="text-xs text-muted-foreground">{name}</dt>
      <dd className="mt-1 flex flex-wrap items-baseline gap-x-2">
        <span
          className="text-2xl font-semibold text-brand-navy tabular-nums"
          data-testid={`${testId}-value`}
        >
          {value}
        </span>
        {detail ? (
          <span
            className="text-xs text-muted-foreground tabular-nums"
            data-testid={`${testId}-detail`}
          >
            {detail}
          </span>
        ) : null}
      </dd>
      {note ? (
        <dd className="mt-1 text-xs" data-testid={`${testId}-note`}>
          {note}
        </dd>
      ) : null}
      <dd className="mt-1 text-xs text-muted-foreground">{hint}</dd>
    </div>
  );
}

/** A rate's count of its n and its interval, as a tile's detail reads them. */
function rateDetail(rate: RateOut): string {
  const interval = rateInterval(rate);
  return interval ? `${rateCount(rate)} · ${interval}` : rateCount(rate);
}

/** The shadowed calls a guard decided, as the figures that leave them out say it. */
export function guardDecidedText(count: number): string {
  return `${counted(count, "shadowed call", "shadowed calls")} a guard decided left out: a guard gives both models the same label.`;
}

/**
 * The calls decided by another model or style, the share this model
 * shadowed, and how often the two labels agree where a model judged.
 */
export function ComparisonTiles({
  comparison,
}: {
  comparison: Pick<
    ComparisonOut,
    "scored" | "self_scored" | "coverage" | "agreement" | "guard_decided"
  >;
}) {
  return (
    <dl className="grid gap-4 sm:grid-cols-3">
      <Tile
        name="Scored"
        testId="comparison-scored"
        value={comparison.scored.toLocaleString("en")}
        note={
          comparison.self_scored > 0
            ? `${counted(comparison.self_scored, "call", "calls")} this model decided itself in this style left out.`
            : undefined
        }
        hint="The campaign's calls another model, or this one in another style, decided in the period."
      />
      <Tile
        name="Coverage"
        testId="comparison-coverage"
        value={formatRate(comparison.coverage)}
        detail={rateDetail(comparison.coverage)}
        hint="Those this model shadowed, of the calls scored."
      />
      <Tile
        name="Agreement"
        testId="comparison-agreement"
        value={formatRate(comparison.agreement)}
        detail={rateDetail(comparison.agreement)}
        note={
          comparison.guard_decided > 0
            ? guardDecidedText(comparison.guard_decided)
            : undefined
        }
        hint="Those it gave the deciding model's label, of the shadowed calls a model judged."
      />
    </dl>
  );
}

/** The labels the confusion lists: the three the models give, then any other the API sent. */
function confusionLabels(cells: readonly ConfusionCellOut[]): string[] {
  const known: readonly string[] = LABELS;
  const extra = [
    ...new Set(cells.flatMap((cell) => [cell.active, cell.candidate])),
  ].filter((label) => !known.includes(label));
  return [...known, ...extra.sort()];
}

/**
 * The deciding model's label (rows) by this model's (columns), agreement on
 * the diagonal. A cell off the diagonal that holds calls is a button: it
 * lists those calls among the disagreements, and again shows them all.
 */
export function ConfusionTable({
  cells,
  guardDecided = 0,
  selected,
  onSelect,
}: {
  cells: readonly ConfusionCellOut[];
  /** The shadowed calls a guard decided, which the confusion leaves out. */
  guardDecided?: number;
  selected: ConfusionCell | null;
  onSelect: (cell: ConfusionCell | null) => void;
}) {
  const heading = useId();
  const labels = confusionLabels(cells);
  const count = (active: string, candidate: string) =>
    cells.find((c) => c.active === active && c.candidate === candidate)
      ?.count ?? 0;
  return (
    <section className="space-y-2" aria-labelledby={heading}>
      <h3 id={heading} className="text-sm font-medium">
        Confusion of labels
      </h3>
      <p
        className="text-xs text-muted-foreground"
        data-testid="comparison-confusion-caption"
      >
        Choose a cell off the diagonal to list its calls below.
        {guardDecided > 0 ? ` ${guardDecidedText(guardDecided)}` : ""}
      </p>
      <Table data-testid="comparison-confusion">
        <TableCaption className="mt-0 mb-2 caption-top text-left text-xs">
          Rows: the deciding model&apos;s label; columns: this model&apos;s,
          over the shadowed calls a model judged.
        </TableCaption>
        <TableHeader>
          <TableRow>
            <TableHead>
              <span className="sr-only">Deciding model</span>
            </TableHead>
            {labels.map((label) => (
              <TableHead key={label} scope="col" className="text-right">
                {labelName(label)}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {labels.map((active) => (
            <TableRow key={active}>
              <TableHead scope="row">{labelName(active)}</TableHead>
              {labels.map((candidate) => {
                const n = count(active, candidate);
                const diagonal = active === candidate;
                const isSelected =
                  selected?.active === active &&
                  selected.candidate === candidate;
                return (
                  <TableCell
                    key={candidate}
                    className={cn(
                      "text-right tabular-nums",
                      diagonal && "bg-brand-mist/60 font-medium",
                      n === 0 && "text-muted-foreground",
                      isSelected &&
                        "bg-muted ring-2 ring-inset ring-brand-navy/40",
                    )}
                    data-testid={`confusion-${active}-${candidate}`}
                    data-selected={isSelected ? "true" : undefined}
                  >
                    {diagonal || n === 0 ? (
                      n.toLocaleString("en")
                    ) : (
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        className="tabular-nums underline"
                        aria-pressed={isSelected}
                        aria-label={`${counted(n, "call", "calls")} the deciding model labelled ${labelName(active)} and this model ${labelName(candidate)}`}
                        onClick={() =>
                          onSelect(isSelected ? null : { active, candidate })
                        }
                      >
                        {n.toLocaleString("en")}
                      </Button>
                    )}
                  </TableCell>
                );
              })}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </section>
  );
}

/**
 * The decisions that would change (ADR-0032): each shadowed call's one
 * engine decision replayed with this model's label and score under the
 * same policy, counted by transition. Continue to stop comes first: it
 * stops outreach to a customer the deciding model kept talking to, the
 * costly change, set apart in neutral emphasis (decision colours belong to
 * decision pills).
 */
export function DecisionChanges({
  comparison,
}: {
  comparison: Pick<
    ComparisonOut,
    "changes" | "replayed" | "unchanged" | "coverage" | "fused_not_replayed"
  >;
}) {
  const heading = useId();
  const changed = comparison.changes.reduce((sum, c) => sum + c.count, 0);
  const notReplayed = comparison.coverage.count - comparison.replayed;
  return (
    <section
      className="space-y-2"
      aria-labelledby={heading}
      data-testid="comparison-changes"
    >
      <h3 id={heading} className="text-sm font-medium">
        Decisions that would change
      </h3>
      <p
        className="text-xs text-muted-foreground"
        data-testid="comparison-replayed"
      >
        {counted(
          comparison.replayed,
          "shadowed call's decision",
          "shadowed calls' decisions",
        )}{" "}
        replayed with this model&apos;s label and score under the same policy:{" "}
        {comparison.unchanged.toLocaleString("en")} unchanged,{" "}
        {changed.toLocaleString("en")} changed.
        {notReplayed > 0
          ? ` ${counted(notReplayed, "shadowed call was", "shadowed calls were")} not replayed: ${
              comparison.fused_not_replayed
                ? "a fused decision never is."
                : "a decision that read more than one input (a fused one) never is."
            }`
          : ""}
      </p>
      {comparison.fused_not_replayed ? (
        <p
          className="text-xs text-muted-foreground"
          data-testid="comparison-fused-not-replayed"
        >
          This campaign decides over windows: a fused decision read its window
          under the policy of its time, even with one input, so it is never
          replayed. These figures count only the decisions it made per
          communication, before it fused, and may be 0 while the coverage is
          not.
        </p>
      ) : null}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Decided</TableHead>
            <TableHead>With this model</TableHead>
            <TableHead className="text-right">Calls</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {comparison.changes.map((change) => {
            const costly = isCostlyChange(change);
            return (
              <TableRow
                key={`${change.before}:${change.after}`}
                data-testid="comparison-change"
                data-costly={costly ? "true" : undefined}
                className={cn(costly && "bg-muted/60 font-semibold")}
              >
                <TableCell>{decisionName(change.before)}</TableCell>
                <TableCell>
                  <span className="flex flex-wrap items-center gap-2">
                    {decisionName(change.after)}
                    {costly ? (
                      <Badge variant="outline" className="font-medium">
                        Costly: outreach would stop
                      </Badge>
                    ) : null}
                  </span>
                </TableCell>
                <TableCell
                  className={cn(
                    "text-right tabular-nums",
                    change.count === 0 && "text-muted-foreground",
                  )}
                >
                  {change.count.toLocaleString("en")}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </section>
  );
}

/** A model's accuracy against the annotators: its rate, its count of n and its interval. */
function AccuracyCells({ rate }: { rate: RateOut }) {
  return (
    <>
      <TableCell className="text-right tabular-nums">
        {formatRate(rate)}
      </TableCell>
      <TableCell className="text-right tabular-nums">
        {rateCount(rate)}
      </TableCell>
      <TableCell className="text-right text-muted-foreground tabular-nums">
        {rateInterval(rate) || "—"}
      </TableCell>
    </>
  );
}

/**
 * The measurement: each model's accuracy against two annotators blind to
 * both, on the same `n` model-judged calls, with the exact McNemar test.
 */
function AnnotatorFigures({ people }: { people: AgainstPeopleOut }) {
  return (
    <div className="space-y-2" data-testid="people-annotation">
      <p className="text-sm">
        <span className="font-medium">{labelSourceName(people.source)}</span>{" "}
        <span className="text-muted-foreground">
          · {labelSourceNote(people.source)} n = {people.n.toLocaleString("en")}
        </span>
      </p>
      {people.n === 0 ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="people-annotation-none"
        >
          No call of these has two annotators&apos; label yet: annotate them to
          measure the two models.
        </p>
      ) : (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Model</TableHead>
                <TableHead className="text-right">Accuracy</TableHead>
                <TableHead className="text-right">Right</TableHead>
                <TableHead className="text-right">Interval</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <TableRow data-testid="people-active">
                <TableCell>Deciding model</TableCell>
                <AccuracyCells rate={people.active} />
              </TableRow>
              <TableRow data-testid="people-candidate">
                <TableCell>This model</TableCell>
                <AccuracyCells rate={people.candidate} />
              </TableRow>
            </TableBody>
          </Table>
          <p className="text-sm" data-testid="comparison-mcnemar">
            {counted(people.b, "call", "calls")} only the deciding model got
            right, {people.c.toLocaleString("en")} only this model; exact
            McNemar p = {formatPValue(people.p_value)}.
          </p>
        </>
      )}
    </div>
  );
}

/**
 * Reviews and overrides, as counts only: a review is of a call the deciding
 * model sent to review, an override of a decision the reviewer disputed, so
 * both favour this model by construction and measure nothing.
 */
function UnmeasuredCounts({
  sources,
}: {
  sources: readonly AgainstPeopleOut[];
}) {
  return (
    <div className="space-y-1" data-testid="people-unmeasured">
      <p className="text-xs font-medium" data-testid="people-caveat">
        {UNMEASURED_CAVEAT}
      </p>
      <ul className="space-y-1 text-sm">
        {sources.map((source) => (
          <li key={source.source} data-testid={`people-${source.source}`}>
            <span className="font-medium">
              {labelSourceName(source.source)}
            </span>{" "}
            <span className="text-muted-foreground">
              · {labelSourceNote(source.source)}
            </span>{" "}
            {source.n === 0
              ? "None in these calls."
              : `${counted(source.n, "call", "calls")}: the reviewer's label is the deciding model's on ${source.active.count.toLocaleString("en")}, this model's on ${source.candidate.count.toLocaleString("en")}.`}
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * The two models against people (ADR-0032). Annotations are the
 * measurement: two people, blind to both models, with each model's accuracy
 * and the exact McNemar test. Reviews and overrides follow as counts alone,
 * without a rate or a p-value: people review the calls the deciding model
 * sent them and override the decisions they dispute, so those labels favour
 * this model by construction.
 */
export function AgainstPeople({
  people,
}: {
  people: readonly AgainstPeopleOut[];
}) {
  const heading = useId();
  const measured = people.find((source) => source.source === MEASURED_SOURCE);
  const others = people.filter((source) => source.source !== MEASURED_SOURCE);
  const labelled = people.some((source) => source.n > 0);
  return (
    <section
      className="space-y-3"
      aria-labelledby={heading}
      data-testid="comparison-people"
    >
      <h3 id={heading} className="text-sm font-medium">
        Against people
      </h3>
      {!labelled ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="comparison-people-none"
        >
          No person has labelled these calls yet: an annotation of one measures
          the two models here.
        </p>
      ) : (
        <>
          {measured ? <AnnotatorFigures people={measured} /> : null}
          {others.some((source) => source.n > 0) ? (
            <UnmeasuredCounts sources={others} />
          ) : null}
        </>
      )}
    </section>
  );
}

/**
 * The figures per scenario, or per writing style, an annotation tagged the
 * calls with: agreement, and each model's accuracy against the annotators,
 * over the calls a model judged; those a guard decided are counted apart.
 */
export function Breakdown({
  title,
  keyHeading,
  empty,
  rows,
  name,
  testId,
}: {
  title: string;
  /** What the first column names: "Scenario", "Style". */
  keyHeading: string;
  empty: string;
  rows: readonly BreakdownOut[];
  name: (key: string) => string;
  testId: string;
}) {
  const heading = useId();
  return (
    <section
      className="space-y-2"
      aria-labelledby={heading}
      data-testid={testId}
    >
      <h3 id={heading} className="text-sm font-medium">
        {title}
      </h3>
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{empty}</p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{keyHeading}</TableHead>
              <TableHead className="text-right">Agreement</TableHead>
              <TableHead className="text-right">
                Deciding model, against annotators
              </TableHead>
              <TableHead className="text-right">
                This model, against annotators
              </TableHead>
              <TableHead className="text-right">Guard-decided</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={row.key} data-testid={`${testId}-row`}>
                <TableCell>{name(row.key)}</TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatRate(row.agreement)}{" "}
                  <span className="text-xs text-muted-foreground">
                    ({rateCount(row.agreement)})
                  </span>
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatRate(row.people.active)}{" "}
                  <span className="text-xs text-muted-foreground">
                    (n = {row.people.n.toLocaleString("en")})
                  </span>
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatRate(row.people.candidate)}{" "}
                  <span className="text-xs text-muted-foreground">
                    (n = {row.people.n.toLocaleString("en")})
                  </span>
                </TableCell>
                <TableCell
                  className={cn(
                    "text-right tabular-nums",
                    row.guard_decided === 0 && "text-muted-foreground",
                  )}
                >
                  {row.guard_decided.toLocaleString("en")}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </section>
  );
}
