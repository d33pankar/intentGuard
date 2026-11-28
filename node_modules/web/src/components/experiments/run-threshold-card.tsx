import type {
  IntervalOut,
  RunThresholdOut,
  ThresholdChoiceOut,
  ThresholdComparisonOut,
} from "@intentguard/api-client";
import Link from "next/link";
import { type ReactNode, useId } from "react";
import { IntervalBar } from "@/components/experiments/share-bar";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { counted } from "@/lib/batches";
import { calibrationParamsText } from "@/lib/experiments/calibration";
import { formatFigure, intervalMethodLabel } from "@/lib/experiments/metrics";
import { runHref } from "@/lib/experiments/routes";
import {
  byCostRatio,
  choicePolicyText,
  choiceValuesText,
  chosenByText,
  formatBounds,
  formatLoss,
  formatRatio,
  formatValue,
  lossScale,
  numbersText,
  objectiveLabel,
  reviewCostsText,
  stageText,
  TIE_RULE,
  tiedText,
  verdictLabel,
} from "@/lib/experiments/thresholds";
import {
  calibrationMethodLabel,
  scoreKindLabel,
} from "@/lib/experiments/vocabulary";
import { shortId } from "@/lib/models";
import { cn } from "@/lib/utils";

/*
 * A `threshold` run's block (ADR-0033): per cost ratio `C_FS : C_FC`
 * (`C_FC` = 1), each threshold or band chosen by each objective, with its
 * normalized loss, false stops, false continues and reviews (rates and
 * intervals as recorded), the gold-Uncertain items it forced to a decision,
 * and its ties; on test, each loss-chosen policy against the accuracy-chosen
 * one of the same costs, with the verdict. Neutral tones, tables and CSS
 * bars only: the decision colours belong to decision pills.
 */

const TERM = "text-muted-foreground";

const PILL =
  "inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset";

/**
 * A verdict in Palette 2's neutral tones. A negative result stands out as
 * much as a positive one (EC4): both are filled navy; only an inconclusive
 * one recedes.
 */
const DECIDED = "bg-brand-navy text-white ring-brand-navy";
const VERDICT_TONES: Readonly<Record<string, string>> = {
  supported: DECIDED,
  not_supported: DECIDED,
  inconclusive: "bg-muted text-muted-foreground ring-border",
};

function Entry({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="contents">
      <dt className={TERM}>{term}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/** A count over its gold items, with its rate and interval below: "1 of 3", "0.333 (0.061 – 0.792)". */
function RateCell({
  count,
  of,
  rate,
  testId,
}: {
  count: number;
  of: number;
  rate: IntervalOut | null;
  testId: string;
}) {
  return (
    <TableCell className="text-right tabular-nums" data-testid={testId}>
      {count} of {of}
      <span className="block text-xs text-muted-foreground">
        {rate
          ? `${formatFigure(rate.estimate)} ${formatBounds(rate, formatFigure)}`
          : "no item"}
      </span>
    </TableCell>
  );
}

function ScoresEntry({ block }: { block: RunThresholdOut }) {
  const { calibration } = block;
  return (
    <Entry term="Scores">
      <span data-testid="threshold-score-kind">
        {scoreKindLabel(block.score_kind)}
      </span>
      {calibration ? (
        <span className="block text-xs" data-testid="threshold-calibration">
          {calibrationMethodLabel(calibration.method)}:{" "}
          <span className="font-mono">
            {calibrationParamsText(calibration.method, calibration.params)}
          </span>
          , applied to the scores the model judged; a guard&apos;s score is a
          rule&apos;s and is never calibrated.
        </span>
      ) : (
        <span className="block text-xs text-muted-foreground">
          No calibration: the model has none for this prompt style.
        </span>
      )}
    </Entry>
  );
}

function SourceEntry({
  block,
  selectedById,
}: {
  block: RunThresholdOut;
  selectedById: string | null;
}) {
  const runId = block.stage === "test" ? selectedById : block.source_run_id;
  return (
    <Entry term={block.stage === "test" ? "Chosen by" : "Rows of"}>
      {runId ? (
        <Link
          className="underline"
          href={runHref(runId)}
          data-testid="threshold-source"
        >
          {block.stage === "test" ? "the selection run" : "the val run"}{" "}
          {shortId(runId)}
        </Link>
      ) : (
        <span className={TERM}>Not recorded</span>
      )}
    </Entry>
  );
}

/** What the block was computed from and over: its stage, scores, items, candidates and settings. */
function BlockSettings({
  block,
  selectedById,
}: {
  block: RunThresholdOut;
  selectedById: string | null;
}) {
  const { counts, settings, candidates } = block;
  const guarded = block.choices[0]?.figures.guard_decided;
  return (
    <dl className="grid grid-cols-[9rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
      <Entry term="Stage">
        <span data-testid="threshold-stage">{stageText(block.stage)}</span>
      </Entry>
      <SourceEntry block={block} selectedById={selectedById} />
      <ScoresEntry block={block} />
      <Entry term="Judged on">
        <span data-testid="threshold-counts">
          {counted(
            counts.stop_or_continue,
            "stop-or-continue item",
            "stop-or-continue items",
          )}{" "}
          ({counts.interested} Interested, {counts.disengaged} Disengaged) of{" "}
          {counts.items};{" "}
          {counted(counts.uncertain, "Uncertain item", "Uncertain items")}{" "}
          counted apart, as the forced column says
        </span>
      </Entry>
      <Entry term="Guards">
        <span data-testid="threshold-guards">
          {counted(
            counts.guard_decided,
            "stop-or-continue item a guard decided",
            "stop-or-continue items guards decided",
          )}
          , the same under every policy
          {guarded && guarded.n > 0
            ? `: ${guarded.false_stop} false ${guarded.false_stop === 1 ? "stop" : "stops"}, ${guarded.false_continue} false ${guarded.false_continue === 1 ? "continue" : "continues"} and ${counted(guarded.review, "review", "reviews")} in every row`
            : ""}
        </span>
      </Entry>
      {candidates ? (
        <Entry term="Candidates">
          {counted(candidates.thresholds, "threshold", "thresholds")} and{" "}
          {counted(candidates.bands, "band", "bands")}: 0, 1 and the midpoints
          between the model&apos;s distinct scores. {TIE_RULE}
        </Entry>
      ) : null}
      <Entry term="Costs assumed">
        <span data-testid="threshold-settings">
          C_FS : C_FC of {numbersText(settings.cost_ratios)} to 1;{" "}
          {reviewCostsText(settings.review_costs)}; by{" "}
          {settings.objectives
            .map((o) => objectiveLabel(o).toLowerCase())
            .join(" and ")}
        </span>
      </Entry>
      <Entry term="Bootstrap">
        <span className="tabular-nums">
          seed {block.seed} · {block.resamples.toLocaleString("en")} resamples
        </span>
      </Entry>
    </dl>
  );
}

function ChoiceRow({
  choice,
  scale,
  interested,
  disengaged,
}: {
  choice: ThresholdChoiceOut;
  scale: number;
  interested: number;
  disengaged: number;
}) {
  const { figures } = choice;
  const tie = tiedText(choice.tied);
  const loss = figures.loss;
  return (
    <TableRow
      data-testid="threshold-choice"
      data-policy={choice.policy}
      data-objective={choice.objective ?? "analytic"}
    >
      <TableCell>
        {choicePolicyText(choice)}
        <span className="block text-xs text-muted-foreground">
          {chosenByText(choice.objective)}
        </span>
      </TableCell>
      <TableCell className="tabular-nums" data-testid="threshold-values">
        {choiceValuesText(choice)}
        {tie ? (
          <span
            className="block text-xs text-muted-foreground"
            data-testid="threshold-tied"
          >
            {tie}
          </span>
        ) : null}
      </TableCell>
      <TableCell
        className="text-right tabular-nums"
        data-testid="threshold-loss"
      >
        {formatLoss(loss.estimate)}
        <span className="block text-xs text-muted-foreground">
          {formatBounds(loss, formatLoss)}
        </span>
      </TableCell>
      <TableCell>
        <IntervalBar
          value={loss.estimate / scale}
          interval={{ low: loss.low / scale, high: loss.high / scale }}
        />
      </TableCell>
      <RateCell
        count={figures.false_stop}
        of={interested}
        rate={figures.false_stop_rate}
        testId="threshold-false-stops"
      />
      <RateCell
        count={figures.false_continue}
        of={disengaged}
        rate={figures.false_continue_rate}
        testId="threshold-false-continues"
      />
      <RateCell
        count={figures.review}
        of={figures.n}
        rate={figures.review_rate}
        testId="threshold-reviews"
      />
      <TableCell
        className="text-right tabular-nums"
        data-testid="threshold-forced"
      >
        {figures.uncertain.forced} of {figures.uncertain.n}
      </TableCell>
    </TableRow>
  );
}

/** One cost ratio's choices: a table of threshold or band, loss, false stops and false continues. */
function CostRatioTable({
  ratio,
  choices,
  block,
}: {
  ratio: number;
  choices: ThresholdChoiceOut[];
  block: RunThresholdOut;
}) {
  const scale = lossScale(choices);
  const headingId = useId();
  return (
    <section
      className="space-y-2"
      data-testid="threshold-ratio"
      data-ratio={ratio}
    >
      <h3 id={headingId} className="text-sm font-medium">
        {formatRatio(ratio)}
        <span className="ml-2 font-normal text-muted-foreground">
          a false stop costs {formatValue(ratio)}, a false continue 1
        </span>
      </h3>
      <Table aria-labelledby={headingId}>
        <TableHeader>
          <TableRow>
            <TableHead>Policy</TableHead>
            <TableHead>Threshold or band</TableHead>
            <TableHead className="text-right">Loss (95% interval)</TableHead>
            <TableHead className="w-28">
              <span className="sr-only">
                Loss on a scale to the largest of this cost ratio
              </span>
            </TableHead>
            <TableHead className="text-right">False stops</TableHead>
            <TableHead className="text-right">False continues</TableHead>
            <TableHead className="text-right">Reviews</TableHead>
            <TableHead className="text-right">Uncertain forced</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {choices.map((choice) => (
            <ChoiceRow
              key={`${choice.policy}-${choice.costs.review}-${choice.objective}`}
              choice={choice}
              scale={scale}
              interested={block.counts.interested}
              disengaged={block.counts.disengaged}
            />
          ))}
        </TableBody>
      </Table>
    </section>
  );
}

/** A comparison's verdict as a pill; a fusion run's comparisons use it too. */
export function VerdictBadge({
  verdict,
  testId = "threshold-verdict",
}: {
  verdict: string;
  testId?: string;
}) {
  return (
    <span
      data-testid={testId}
      data-verdict={verdict}
      className={cn(
        PILL,
        Object.hasOwn(VERDICT_TONES, verdict)
          ? VERDICT_TONES[verdict]
          : VERDICT_TONES.inconclusive,
      )}
    >
      {verdictLabel(verdict)}
    </span>
  );
}

/** On test: each loss-chosen (and analytic) policy against the accuracy-chosen one of the same costs. */
function ComparisonsTable({
  comparisons,
}: {
  comparisons: readonly ThresholdComparisonOut[];
}) {
  const headingId = useId();
  return (
    <section className="space-y-2" data-testid="threshold-comparisons">
      <h3 id={headingId} className="text-sm font-medium">
        Against the accuracy choice
      </h3>
      <p className="text-xs text-muted-foreground">
        The loss of each policy minus that of the accuracy-chosen policy of the
        same kind and costs, item by item, with a bootstrap interval. Supported:
        below zero and the interval excludes zero; not supported: above zero and
        the interval excludes zero; inconclusive otherwise.
      </p>
      <Table aria-labelledby={headingId}>
        <TableHeader>
          <TableRow>
            <TableHead>Cost ratio</TableHead>
            <TableHead>Policy</TableHead>
            <TableHead>Chosen by</TableHead>
            <TableHead className="text-right">
              Difference in loss (95% interval)
            </TableHead>
            <TableHead>Verdict</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {comparisons.map((c) => (
            <TableRow
              key={`${c.cost_ratio}-${c.policy}-${c.review_cost}-${c.chosen_by}`}
              data-testid="threshold-comparison"
            >
              <TableCell className="tabular-nums">
                {formatRatio(c.cost_ratio)}
              </TableCell>
              <TableCell>
                {choicePolicyText({
                  policy: c.policy,
                  costs: {
                    false_stop: c.cost_ratio,
                    false_continue: 1,
                    review: c.review_cost,
                  },
                })}
              </TableCell>
              <TableCell>
                {objectiveLabel(c.chosen_by)} against{" "}
                {objectiveLabel(c.against).toLowerCase()}
              </TableCell>
              <TableCell
                className="text-right tabular-nums"
                data-testid="threshold-difference"
              >
                {formatLoss(c.difference.estimate)}
                <span className="block text-xs text-muted-foreground">
                  {formatBounds(c.difference, formatLoss)},{" "}
                  {intervalMethodLabel(c.difference.method)}, n ={" "}
                  {c.difference.n}
                </span>
              </TableCell>
              <TableCell>
                <VerdictBadge verdict={c.verdict} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </section>
  );
}

/**
 * The thresholds a `threshold` run chose or applied, by cost ratio; the
 * comparisons on a test run.
 */
export function RunThresholdCard({
  block,
  selectedById,
}: {
  block: RunThresholdOut;
  /** A test run's selection run, whose choices it froze. */
  selectedById: string | null;
}) {
  const groups = byCostRatio(block.choices);
  return (
    <Card data-testid="run-threshold">
      <CardHeader>
        <CardTitle>Thresholds by cost</CardTitle>
        <CardDescription>
          {block.stage === "test"
            ? "What the choices of its selection run did on the test split, judged on the stop-or-continue items. "
            : "Chosen on these val rows, judged on the stop-or-continue items, per cost ratio and objective. "}
          The loss is (C_FS × false stops + C_FC × false continues + C_R ×
          reviews) / items, with a bootstrap interval; the rates have Wilson
          intervals. The costs are assumptions, not measurements.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <BlockSettings block={block} selectedById={selectedById} />
        {groups.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            This run records no choice.
          </p>
        ) : (
          groups.map((group) => (
            <CostRatioTable
              key={group.ratio}
              ratio={group.ratio}
              choices={group.choices}
              block={block}
            />
          ))
        )}
        {block.stage === "test" ? (
          block.comparisons.length > 0 ? (
            <ComparisonsTable comparisons={block.comparisons} />
          ) : (
            <p className="text-sm text-muted-foreground">
              This run records no comparison.
            </p>
          )
        ) : null}
      </CardContent>
    </Card>
  );
}
