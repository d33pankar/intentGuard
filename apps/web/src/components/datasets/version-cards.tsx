"use client";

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
  type CountRows,
  exclusionReasonName,
  labelSourceName,
  multichannelParts,
  splitName,
  versionCounts,
  versionExclusions,
} from "@/lib/datasets/versions";
import {
  annotationLabelName,
  scenarioName,
  styleName,
} from "@/lib/datasets/vocabulary";

/*
 * The cards of a dataset version's page (ADR-0028, ADR-0029): its counts,
 * its checksums, and what the cut left out.
 */

/** One dimension's counts as a small table: each value and how many items hold it. */
function Counts({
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
    <section className="space-y-1" data-testid={testId}>
      <h3 className="text-sm font-medium">{title}</h3>
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">None set.</p>
      ) : (
        <dl className="grid grid-cols-[minmax(0,1fr)_4rem] gap-x-3 gap-y-0.5 text-sm">
          {rows.map(([value, n]) => (
            <div key={value} className="contents">
              <dt className="truncate text-muted-foreground" title={value}>
                {name(value)}
              </dt>
              <dd
                className="text-right tabular-nums"
                data-testid={`${testId}-${value}`}
              >
                {n.toLocaleString("en")}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  );
}

export function CountsCard({ version }: { version: DatasetVersionDetailOut }) {
  const counts = versionCounts(version.counts);
  return (
    <Card data-testid="version-counts">
      <CardHeader>
        <CardTitle>Counts</CardTitle>
        <CardDescription>
          {counted(counts.items ?? version.item_count, "item", "items")} by
          split, label, scenario and style. Items whose scenario or style was
          left blank are not counted under it.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-6 sm:grid-cols-2">
        <Counts
          title="Split"
          rows={counts.split}
          name={splitName}
          testId="count-split"
        />
        <Counts
          title="Label"
          rows={counts.label}
          name={annotationLabelName}
          testId="count-label"
        />
        <Counts
          title="Scenario"
          rows={counts.scenario}
          name={scenarioName}
          testId="count-scenario"
        />
        <Counts
          title="Style"
          rows={counts.style}
          name={styleName}
          testId="count-style"
        />
      </CardContent>
    </Card>
  );
}

/** A checksum, whole: it is what another checkout compares. */
function Checksum({
  name,
  value,
  testId,
}: {
  name: string;
  value: string;
  testId?: string;
}) {
  return (
    <div className="contents">
      <dt className="text-muted-foreground">{name}</dt>
      <dd
        className="break-all font-mono text-xs leading-5"
        data-testid={testId}
      >
        {value || "—"}
      </dd>
    </div>
  );
}

export function ChecksumsCard({
  version,
}: {
  version: DatasetVersionDetailOut;
}) {
  const files = Object.entries(version.file_checksums).sort(([a], [b]) =>
    a.localeCompare(b),
  );
  return (
    <Card data-testid="version-checksums">
      <CardHeader>
        <CardTitle>Checksums</CardTitle>
        <CardDescription>
          SHA-256 of the canonical manifest and of the items&apos; keys, text
          hashes, labels and splits: the same items give the same checksums.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
          <Checksum
            name="Content"
            value={version.content_sha256}
            testId="content-sha256"
          />
          <Checksum
            name="Manifest"
            value={version.manifest_sha256}
            testId="manifest-sha256"
          />
          {files.map(([file, sha]) => (
            <Checksum key={file} name={file} value={sha} />
          ))}
        </dl>
      </CardContent>
    </Card>
  );
}

/**
 * The labelled examples the cut left out, by reason, with their keys when
 * the version lists them (communication ids, never a text). Nothing shows
 * when every example entered.
 */
export function ExclusionsCard({
  version,
}: {
  version: DatasetVersionDetailOut;
}) {
  const exclusions = versionExclusions(version.provenance);
  if (exclusions.length === 0) {
    return null;
  }
  const total = exclusions.reduce((sum, e) => sum + e.count, 0);
  return (
    <Card data-testid="version-exclusions">
      <CardHeader>
        <CardTitle>Left out</CardTitle>
        <CardDescription data-testid="version-excluded-total">
          {counted(total, "labelled example was", "labelled examples were")}{" "}
          left out of this version.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="space-y-2 text-sm">
          {exclusions.map((exclusion) => (
            <li key={exclusion.reason} data-testid="version-exclusion">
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
      </CardContent>
    </Card>
  );
}

/** Keys of texts the version lists, with "and more" when it lists only the first. */
function KeyList({ keys, total }: { keys: string[]; total: number }) {
  if (keys.length === 0) {
    return null;
  }
  return (
    <span className="block break-all font-mono text-xs text-muted-foreground">
      {keys.join(", ")}
      {keys.length < total ? " and more" : ""}
    </span>
  );
}

/**
 * A multichannel version's cases (slice 4.9): how many, by split and by the
 * case's label, and how complete its texts' own labels are, by where they
 * came from (`provenance.text_labels`). Keys only, never a text. Nothing
 * shows for an intent version.
 */
export function CasesCard({ version }: { version: DatasetVersionDetailOut }) {
  const parts = multichannelParts(version.counts, version.provenance);
  if (!parts) {
    return null;
  }
  const labels = parts.textLabels;
  return (
    <Card data-testid="version-cases">
      <CardHeader>
        <CardTitle>Cases</CardTitle>
        <CardDescription data-testid="version-cases-total">
          {counted(parts.cases, "case", "cases")}
          {parts.texts === null
            ? ""
            : ` of ${counted(parts.texts, "text", "texts")}`}
          : a case is one customer in one campaign over one window, and its
          texts share its split and its label.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-6 sm:grid-cols-2">
        <Counts
          title="Cases by split"
          rows={parts.splitCases}
          name={splitName}
          testId="count-case-split"
        />
        <Counts
          title="Cases by label"
          rows={parts.caseLabel}
          name={annotationLabelName}
          testId="count-case-label"
        />
        {labels ? (
          <section
            className="space-y-2 sm:col-span-2"
            data-testid="version-text-labels"
          >
            <h3 className="text-sm font-medium">The texts&apos; own labels</h3>
            <p className="text-sm" data-testid="text-labels-labelled">
              {labels.labelled === null
                ? "Not recorded."
                : `${counted(labels.labelled, "text has a label of its own", "texts have labels of their own")}, from a communication's annotation or review.`}
            </p>
            <Counts
              title="By source"
              rows={labels.sources}
              name={labelSourceName}
              testId="count-text-label-source"
            />
            {labels.unlabelled.count > 0 ? (
              <p className="text-sm" data-testid="text-labels-unlabelled">
                {counted(
                  labels.unlabelled.count,
                  "text has no label of its own",
                  "texts have no label of their own",
                )}
                ; the case&apos;s label stands for them.
                <KeyList
                  keys={labels.unlabelled.keys}
                  total={labels.unlabelled.count}
                />
              </p>
            ) : null}
            {labels.conflicting.count > 0 ? (
              <p className="text-sm" data-testid="text-labels-conflicting">
                {counted(labels.conflicting.count, "text was", "texts were")}{" "}
                labelled differently by two tasks, so left blank.
                <KeyList
                  keys={labels.conflicting.keys}
                  total={labels.conflicting.count}
                />
              </p>
            ) : null}
          </section>
        ) : null}
      </CardContent>
    </Card>
  );
}
