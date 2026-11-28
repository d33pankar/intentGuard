import type {
  FusionLearnedOut,
  FusionWeightedOut,
  RunFusionOut,
} from "@intentguard/api-client";
import Link from "next/link";
import type { ReactNode } from "react";
import {
  LEARNED_FORMULA,
  LearnedCoefficients,
} from "@/components/experiments/learned-coefficients";
import {
  FusionComparisonsTable,
  FusionOverallTable,
  FusionPatternTable,
} from "@/components/experiments/run-fusion-table";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { counted } from "@/lib/batches";
import { annotationLabelName } from "@/lib/datasets/vocabulary";
import { calibrationParamsText } from "@/lib/experiments/calibration";
import {
  fitRowsOf,
  formatNumber,
  isFitted,
  learnedChoiceText,
  readLearned,
  splitCases,
  weightsText,
} from "@/lib/experiments/fusion";
import { runHref } from "@/lib/experiments/routes";
import {
  formatLoss,
  formatValue,
  numbersText,
  objectiveLabel,
  tiedText,
} from "@/lib/experiments/thresholds";
import {
  calibrationMethodLabel,
  scoreKindLabel,
} from "@/lib/experiments/vocabulary";
import { shortId } from "@/lib/models";
import { WITHIN_CHANNEL } from "@/lib/windows";

/*
 * A `fusion` run's block (slice 4.9, H3): what it was computed from and
 * over, the weights `weighted` chose and the numbers `learned` fitted (or
 * why it was not run), the method-by-pattern table, and on test the
 * comparisons with average. Keys, counts and figures only: no text.
 */

const TERM = "text-muted-foreground";

function Entry({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="contents">
      <dt className={TERM}>{term}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/** A band number as the run recorded it, or "not recorded": never one made up. */
function recorded(value: number | undefined): string {
  return typeof value === "number" && Number.isFinite(value)
    ? formatValue(value)
    : "not recorded";
}

/** Which of a channel's communications the run's methods read, in words. */
function withinChannelText(rule: string): string {
  const known = WITHIN_CHANNEL.find((w) => w.value === rule);
  return known ? known.label : rule || "not recorded";
}

function stageText(stage: string): string {
  switch (stage) {
    case "selection":
      return "Selection: weights chosen on val, learned fitted on train; the test split is unread";
    case "test":
      return "Test: the selection's choices, frozen";
    default:
      return stage;
  }
}

function ScoresEntry({ block }: { block: RunFusionOut }) {
  const { calibration } = block;
  return (
    <Entry term="Scores">
      <span data-testid="fusion-score-kind">
        {scoreKindLabel(block.score_kind)}
      </span>
      {calibration ? (
        <span className="block text-xs">
          {calibrationMethodLabel(calibration.method)}:{" "}
          <span className="font-mono">
            {calibrationParamsText(calibration.method, calibration.params)}
          </span>
          , applied to the scores the model judged; a guard&apos;s score is a
          rule&apos;s and is never calibrated.
        </span>
      ) : null}
    </Entry>
  );
}

/** The cases of each split the run read: how many, their texts and their labels. */
function CasesEntry({ block }: { block: RunFusionOut }) {
  const splits = splitCases(block.counts);
  return (
    <Entry term="Cases">
      {splits.length === 0 ? (
        <span className={TERM}>Not recorded</span>
      ) : (
        <ul data-testid="fusion-counts">
          {splits.map((s) => (
            <li key={s.split} data-split={s.split}>
              {s.split}: {counted(s.cases, "case", "cases")},{" "}
              {counted(s.texts, "text", "texts")}
              {s.labels.length > 0
                ? ` (${s.labels
                    .map(([label, n]) => `${n} ${annotationLabelName(label)}`)
                    .join(", ")})`
                : ""}
            </li>
          ))}
        </ul>
      )}
    </Entry>
  );
}

/** What the block was computed from and over: its stage, scores, cases, band, costs and grids. */
function BlockSettings({ block }: { block: RunFusionOut }) {
  const { settings, costs } = block;
  const band = settings.band;
  return (
    <dl className="grid grid-cols-[9rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
      <Entry term="Stage">
        <span data-testid="fusion-stage">{stageText(block.stage)}</span>
      </Entry>
      {block.stage === "test" ? (
        <Entry term="Chosen by">
          {block.selection_run_id ? (
            <Link
              className="underline"
              href={runHref(block.selection_run_id)}
              data-testid="fusion-selection-run"
            >
              the selection run {shortId(block.selection_run_id)}
            </Link>
          ) : (
            <span className={TERM}>Not recorded</span>
          )}
        </Entry>
      ) : null}
      <ScoresEntry block={block} />
      <CasesEntry block={block} />
      <Entry term="Band">
        <span data-testid="fusion-band">
          threshold {recorded(band.threshold)}, review{" "}
          {recorded(band.review_low)} – {recorded(band.review_high)}, for every
          method
        </span>
      </Entry>
      <Entry term="Within a channel">
        <span data-testid="fusion-within-channel">
          {withinChannelText(settings.within_channel)}
        </span>
      </Entry>
      <Entry term="Conflicts">
        <span data-testid="fusion-conflicts">
          {settings.review_on_conflict
            ? "An Interested and a Disengaged channel in one case go to review"
            : "Fused like any other case, never sent to review for the conflict"}
        </span>
      </Entry>
      <Entry term="Costs assumed">
        <span data-testid="fusion-costs">
          C_FS : C_FC of {formatValue(costs.false_stop)} to{" "}
          {formatValue(costs.false_continue)}; a review costs{" "}
          {formatValue(costs.review)}
        </span>
      </Entry>
      <Entry term="Weight grid">
        <span data-testid="fusion-grid">
          {numbersText(settings.weight_grid)} per channel (
          {settings.channels.join(", ")}), not all 0
        </span>
      </Entry>
      <Entry term="Regularization">
        <span data-testid="fusion-regularization">
          C of {numbersText(settings.regularization)}, chosen by the val loss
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

function WeightedChoice({ weighted }: { weighted: FusionWeightedOut }) {
  const tie = tiedText(weighted.tied);
  return (
    <section className="space-y-1" data-testid="fusion-weighted">
      <h3 className="text-sm font-medium">Weighted</h3>
      <p className="text-sm" data-testid="fusion-weights">
        {weightsText(weighted.weights)}
      </p>
      <p className="text-xs text-muted-foreground">
        Val loss {formatLoss(weighted.loss)}, chosen by{" "}
        {objectiveLabel(weighted.selected_by).toLowerCase()} from{" "}
        {counted(weighted.candidates, "grid point", "grid points")}
        {tie ? `, ${tie}` : ""}.
      </p>
    </section>
  );
}

function Candidates({ learned }: { learned: FusionLearnedOut }) {
  if (learned.candidates.length === 0) {
    return null;
  }
  return (
    <ul
      className="text-xs text-muted-foreground"
      data-testid="fusion-candidates"
    >
      {learned.candidates.map((c) => (
        <li key={c.C} className="tabular-nums">
          C = {formatNumber(c.C)}:{" "}
          {c.status === "fitted" && typeof c.loss === "number"
            ? `val loss ${formatLoss(c.loss)}${c.C === learned.C ? " (chosen)" : ""}`
            : `${c.status === "refused" ? "refused" : c.status}${c.reason ? ` (${c.reason})` : ""}`}
        </li>
      ))}
    </ul>
  );
}

/**
 * The train rows learned was fitted on, by case label: the rows rules 1 to
 * 3 (an opt-out, no input that counts, a conflict) decide are left out.
 */
function FitRows({ learned }: { learned: FusionLearnedOut }) {
  const rows = fitRowsOf(learned);
  const total = rows.reduce((sum, [, n]) => sum + n, 0);
  const labels =
    rows.length > 0
      ? ` (${rows.map(([label, n]) => `${n} ${annotationLabelName(label)}`).join(", ")})`
      : "";
  return (
    <p className="text-xs text-muted-foreground" data-testid="fusion-fit-rows">
      {learned.status === "fitted"
        ? `Fitted on ${counted(total, "train row", "train rows")}${labels}`
        : `Train held ${counted(total, "row", "rows")} to fit on${labels}`}
      : each a case under a pattern that reaches the band (no opt-out, an input
      that counts, no conflict). Rules 1 to 3 decide the other rows, which the
      loss still counts.
    </p>
  );
}

function LearnedChoice({ learned }: { learned: FusionLearnedOut }) {
  const numbers = isFitted(learned) ? readLearned(learned.learned) : null;
  const choice = learnedChoiceText(learned);
  if (!numbers) {
    return (
      <section className="space-y-1" data-testid="fusion-learned">
        <h3 className="text-sm font-medium">Learned</h3>
        <p className="text-sm" data-testid="fusion-learned-not-run">
          Not run{learned.reason ? `: ${learned.reason}` : ""}. The table shows
          no learned figures, and no policy version can carry its numbers.
        </p>
        <FitRows learned={learned} />
        <Candidates learned={learned} />
      </section>
    );
  }
  return (
    <section className="space-y-2" data-testid="fusion-learned">
      <h3 className="text-sm font-medium">Learned</h3>
      <p className="text-sm" data-testid="fusion-learned-choice">
        {choice.charAt(0).toUpperCase() + choice.slice(1)}
        {typeof learned.loss === "number"
          ? `, val loss ${formatLoss(learned.loss)}`
          : ""}
        .
      </p>
      <FitRows learned={learned} />
      <LearnedCoefficients numbers={numbers} linkRuns />
      <p className="text-xs text-muted-foreground">{LEARNED_FORMULA}</p>
      <Candidates learned={learned} />
    </section>
  );
}

/**
 * The fusions a `fusion` run chose or applied, by pattern of channels; the
 * comparisons with average on a test run.
 */
export function RunFusionCard({
  block,
  provisional = false,
}: {
  block: RunFusionOut;
  /** Whether the run's dataset version is provisional: its verdicts say so. */
  provisional?: boolean;
}) {
  return (
    <Card data-testid="run-fusion">
      <CardHeader>
        <CardTitle>Fusion by pattern</CardTitle>
        <CardDescription>
          {block.stage === "test"
            ? "What the choices of its selection run did on the test cases. "
            : "Chosen on these val cases: weighted's weights from the grid, learned's numbers fitted on train with their C chosen on val. "}
          Every case is decided under each of the seven patterns of its call,
          email and form, its label the truth under all of them. The costs are
          assumptions, not measurements.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <BlockSettings block={block} />
        <div className="grid gap-6 lg:grid-cols-2">
          <WeightedChoice weighted={block.choices.weighted} />
          <LearnedChoice learned={block.choices.learned} />
        </div>
        <FusionPatternTable block={block} />
        <FusionOverallTable block={block} />
        {block.stage === "test" ? (
          block.comparisons.length > 0 ? (
            <FusionComparisonsTable
              comparisons={block.comparisons}
              provisional={provisional}
            />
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
