import Link from "next/link";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { channelName } from "@/lib/communications";
import { formatNumber, type LearnedNumbers } from "@/lib/experiments/fusion";
import { runHref } from "@/lib/experiments/routes";
import { shortId } from "@/lib/models";

/*
 * A learned fusion's seven numbers (slice 4.9), read-only wherever they
 * show: a fusion run's choice and a policy version that carries them. The
 * fused score is the sigmoid of the intercept plus, per channel, its score
 * coefficient times its score (0.5 when the window has nothing from it) and
 * its presence coefficient when it was heard from.
 */

/** How the numbers combine, in a sentence beside them. */
export const LEARNED_FORMULA =
  "The fused score is the sigmoid of the intercept plus, for each channel, its score coefficient times its score (0.5 when the window has nothing from it) and its presence coefficient when the window heard from it.";

/** The run that fitted the numbers: a link for members who read runs, its short id otherwise. */
function FittedBy({ runId, linked }: { runId: string; linked: boolean }) {
  if (!runId) {
    return <span className="text-muted-foreground">Stated by hand</span>;
  }
  return linked ? (
    <Link className="underline" href={runHref(runId)}>
      the fusion run {shortId(runId)}
    </Link>
  ) : (
    <span className="font-mono text-xs">run {shortId(runId)}</span>
  );
}

/**
 * The intercept, what fitted the numbers, and per channel the score and
 * presence coefficients. `fittedBy` false leaves out the fitting run (a
 * run's own choice names itself).
 */
export function LearnedCoefficients({
  numbers,
  linkRuns = false,
  fittedBy = true,
  testId = "learned-coefficients",
}: {
  numbers: LearnedNumbers;
  /** Whether the member reads research runs: the fitting run is a link. */
  linkRuns?: boolean;
  fittedBy?: boolean;
  testId?: string;
}) {
  return (
    <div className="space-y-2" data-testid={testId}>
      <dl className="grid grid-cols-[9rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Intercept</dt>
        <dd className="tabular-nums" data-testid="learned-intercept">
          {formatNumber(numbers.intercept)}
        </dd>
        {fittedBy ? (
          <>
            <dt className="text-muted-foreground">Fitted by</dt>
            <dd data-testid="learned-fitted-by">
              <FittedBy runId={numbers.fittedBy} linked={linkRuns} />
            </dd>
          </>
        ) : null}
      </dl>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Channel</TableHead>
            <TableHead className="text-right">Score coefficient</TableHead>
            <TableHead className="text-right">Presence coefficient</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {numbers.channels.map((channel) => (
            <TableRow
              key={channel}
              data-testid="learned-channel"
              data-channel={channel}
            >
              <TableCell>{channelName(channel)}</TableCell>
              <TableCell
                className="text-right tabular-nums"
                data-testid="learned-score"
              >
                {Object.hasOwn(numbers.score, channel)
                  ? formatNumber(numbers.score[channel])
                  : "—"}
              </TableCell>
              <TableCell
                className="text-right tabular-nums"
                data-testid="learned-presence"
              >
                {Object.hasOwn(numbers.presence, channel)
                  ? formatNumber(numbers.presence[channel])
                  : "—"}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
