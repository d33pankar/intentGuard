import type { DatasetVersionPreviewOut } from "@intentguard/api-client";
import { LeakageChecks } from "@/components/datasets/leakage-card";
import { VersionProblem } from "@/components/datasets/version-problem";
import { counted } from "@/lib/batches";
import { formatShare } from "@/lib/datasets/figures";
import { leakageReport } from "@/lib/datasets/leakage";
import {
  type CountRows,
  exclusionReasonName,
  MAX_STRANDED_SHARE,
  refusalProblem,
  splitName,
  strandedOf,
  versionCounts,
  versionExclusions,
} from "@/lib/datasets/versions";
import { annotationLabelName } from "@/lib/datasets/vocabulary";

/*
 * What a cut would do (`dataset_versions_preview`, ADR-0031), shown in the
 * "Create dataset version" dialog before anything is written: the items
 * per split and label, what would be left out and why, what would be
 * stranded by registered test splits, the leakage report, and the refusal
 * the cut would meet. Items are named by key, never by text. No version is
 * written, so the organization's test set is not fixed by looking.
 */

function CountsLine({
  title,
  rows,
  name,
  testId,
}: {
  title: string;
  rows: CountRows;
  name: (value: string) => string;
  testId: string;
}) {
  return (
    <p data-testid={testId}>
      <span className="text-muted-foreground">{title}: </span>
      {rows.length === 0
        ? "none"
        : rows
            .map(([value, n]) => `${name(value)} ${n.toLocaleString("en")}`)
            .join(" · ")}
    </p>
  );
}

function StrandedNote({ preview }: { preview: DatasetVersionPreviewOut }) {
  const stranded = strandedOf(preview.stranded);
  if (stranded.count === 0) {
    return null;
  }
  return (
    <div className="space-y-1" data-testid="preview-stranded">
      <p>
        <span className="font-medium tabular-nums">
          {counted(stranded.count, "item", "items")}
        </span>{" "}
        ({formatShare(stranded.share)} of those considered) would be stranded:
        their texts are in a registered test split while an earlier version
        trained or validated on them, so they enter no split. Above{" "}
        {formatShare(MAX_STRANDED_SHARE)} the cut is refused.
      </p>
      {stranded.keys.length > 0 ? (
        <p className="break-all font-mono text-xs text-muted-foreground">
          {stranded.keys.join(", ")}
          {stranded.keys.length < stranded.count ? " and more" : ""}
        </p>
      ) : null}
    </div>
  );
}

function ExcludedList({ preview }: { preview: DatasetVersionPreviewOut }) {
  const exclusions = versionExclusions({ excluded: preview.excluded });
  if (exclusions.length === 0) {
    return (
      <p className="text-muted-foreground" data-testid="preview-excluded">
        No labelled example would be left out.
      </p>
    );
  }
  return (
    <ul className="space-y-1" data-testid="preview-excluded">
      {exclusions.map((exclusion) => (
        <li key={exclusion.reason} data-testid="preview-exclusion">
          <span className="font-medium tabular-nums">
            {exclusion.count.toLocaleString("en")}
          </span>{" "}
          {exclusionReasonName(exclusion.reason)}
          {exclusion.keys.length > 0 ? (
            <span className="block break-all font-mono text-xs text-muted-foreground">
              {exclusion.keys.join(", ")}
              {exclusion.keys.length < exclusion.count ? " and more" : ""}
            </span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

export function VersionPreview({
  preview,
}: {
  preview: DatasetVersionPreviewOut;
}) {
  const counts = versionCounts(preview.counts);
  const report = leakageReport(preview.leakage_report);
  return (
    <section
      className="space-y-3 rounded-md border bg-muted/40 px-3 py-3 text-sm"
      data-testid="version-preview"
      data-refused={preview.refusal ? preview.refusal.code : undefined}
      aria-label="What the cut would do"
    >
      <output className="block font-medium" data-testid="preview-summary">
        {preview.refusal
          ? "This cut would be refused. No version was written."
          : `This cut would write ${counted(preview.item_count, "item", "items")}. No version is written until you create it.`}
      </output>
      {preview.refusal ? (
        <VersionProblem error={refusalProblem(preview.refusal)} previewed />
      ) : null}
      <div className="space-y-1">
        <CountsLine
          title="Splits"
          rows={counts.split}
          name={splitName}
          testId="preview-splits"
        />
        <CountsLine
          title="Labels"
          rows={counts.label}
          name={annotationLabelName}
          testId="preview-labels"
        />
      </div>
      <div className="space-y-1">
        <h3 className="font-medium">Left out</h3>
        <ExcludedList preview={preview} />
        <StrandedNote preview={preview} />
      </div>
      {report ? (
        <div className="space-y-2" data-testid="preview-leakage">
          <h3 className="font-medium">Leakage report</h3>
          <LeakageChecks
            report={report}
            failedText="A check fails: the cut would be refused."
          />
        </div>
      ) : null}
    </section>
  );
}
