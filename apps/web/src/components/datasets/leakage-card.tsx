import type { DatasetVersionDetailOut } from "@intentguard/api-client";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { counted } from "@/lib/batches";
import {
  type LeakageCheck,
  type LeakageFinding,
  type LeakageReportView,
  leakageCheckName,
  leakageReport,
} from "@/lib/datasets/leakage";
import { cn } from "@/lib/utils";

/**
 * The items a check or finding names, by key: as the pairs it found (`a ~ b`
 * for near-duplicates, `part ⊂ whole` for containments), else one by one;
 * "and more" when the report lists only the first.
 */
function NamedItems({
  finding,
  joiner,
}: {
  finding: LeakageFinding;
  joiner: string;
}) {
  const named =
    finding.pairs.length > 0
      ? finding.pairs.map(([a, b]) => `${a} ${joiner} ${b}`)
      : finding.keys;
  // The distinct items listed; fewer than the count means the report kept the first.
  const listed =
    finding.pairs.length > 0
      ? new Set(finding.pairs.flat()).size
      : finding.keys.length;
  return (
    <span
      className="block break-all font-mono text-xs text-muted-foreground"
      data-testid="leakage-items"
    >
      {counted(finding.count, "item", "items")}
      {finding.pairs.length > 0 ? ", in pairs" : ""}: {named.join(", ")}
      {listed < finding.count ? " and more" : ""}
    </span>
  );
}

function CheckRow({ check }: { check: LeakageCheck }) {
  return (
    <li className="space-y-0.5" data-testid="leakage-check">
      <span className="flex flex-wrap items-baseline gap-x-2">
        <span
          className={cn(
            "rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset",
            check.passed
              ? "bg-brand-mist text-brand-navy ring-brand-sky/30"
              : "bg-brand-navy text-white ring-brand-navy",
          )}
        >
          {check.passed ? "Passed" : "Failed"}
        </span>
        <span>{leakageCheckName(check.name)}</span>
      </span>
      {check.count > 0 ? <NamedItems finding={check} joiner="~" /> : null}
    </li>
  );
}

/** Findings that refuse nothing: a note for the researcher to weigh, never a failure. */
function ReportedNote({ findings }: { findings: LeakageFinding[] }) {
  const found = findings.filter((finding) => finding.count > 0);
  if (found.length === 0) {
    return null;
  }
  return (
    <div
      className="space-y-1 rounded-md border bg-muted/40 px-3 py-2"
      data-testid="leakage-reported"
    >
      <p className="text-xs font-medium">Reported, refusing nothing</p>
      {found.map((finding) => (
        <p key={finding.name} className="text-xs">
          {leakageCheckName(finding.name)} (each pair as part ⊂ whole):
          <NamedItems finding={finding} joiner="⊂" />
        </p>
      ))}
    </div>
  );
}

function ComparedNote({ report }: { report: LeakageReportView }) {
  const { registeredTestTexts, trainedElsewhereTexts, clearLines, probeLines } =
    report;
  if (
    registeredTestTexts === null &&
    trainedElsewhereTexts === null &&
    clearLines === null &&
    probeLines === null
  ) {
    return null;
  }
  return (
    <p className="text-xs text-muted-foreground" data-testid="leakage-compared">
      Compared with{" "}
      {counted(
        registeredTestTexts ?? 0,
        "registered test text",
        "registered test texts",
      )}{" "}
      and{" "}
      {counted(
        trainedElsewhereTexts ?? 0,
        "text another dataset trains or validates on",
        "texts other datasets train or validate on",
      )}{" "}
      by hash, and the baseline&apos;s{" "}
      {counted(clearLines ?? 0, "training line", "training lines")} and{" "}
      {counted(probeLines ?? 0, "probe line", "probe lines")}.
    </p>
  );
}

/**
 * A leakage report's checks, its findings that refuse nothing, and what
 * they compared against: a version's report, or the one a cut would write.
 */
export function LeakageChecks({
  report,
  failedText,
}: {
  report: LeakageReportView;
  /** What a failed report means where it is shown. */
  failedText: string;
}) {
  return (
    <>
      <p data-testid="leakage-passed">
        {report.passed ? "Every check passed." : failedText}
      </p>
      <ul className="space-y-2">
        {report.checks.map((check) => (
          <CheckRow key={check.name} check={check} />
        ))}
      </ul>
      <ReportedNote findings={report.reported} />
      <ComparedNote report={report} />
    </>
  );
}

/**
 * A version's leakage report (`domain/leakage.py`): each check a cut must
 * pass, a finding reported beside them that refuses nothing, and what the
 * checks compared against. Items are named by key, never by text.
 */
export function LeakageCard({ version }: { version: DatasetVersionDetailOut }) {
  const report = leakageReport(version.leakage_report);
  return (
    <Card data-testid="version-leakage">
      <CardHeader>
        <CardTitle>Leakage report</CardTitle>
        <CardDescription>
          {report === null
            ? "This version carries no leakage report: it was registered from the repository."
            : "Checked before the version was cut; a failed check refuses it. Items are named by key, never by text."}
        </CardDescription>
      </CardHeader>
      {report === null ? null : (
        <CardContent className="space-y-3 text-sm">
          <LeakageChecks
            report={report}
            failedText="A check failed when this report was recorded."
          />
        </CardContent>
      )}
    </Card>
  );
}
