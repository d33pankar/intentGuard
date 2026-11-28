import type { ExperimentRunDetailOut } from "@intentguard/api-client";
import Link from "next/link";
import type { ReactNode } from "react";
import { ProvisionalBadge } from "@/components/experiments/run-badges";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { versionHref } from "@/lib/datasets/routes";
import { splitName } from "@/lib/datasets/versions";
import {
  codeFingerprint,
  NOT_RECORDED,
  runDataLabel,
  treeText,
} from "@/lib/experiments/runs";
import { formatDate } from "@/lib/format";
import { plainEntries } from "@/lib/model-metrics";
import { modelHref, modelName } from "@/lib/models";

/*
 * Where a run's numbers come from (ADR-0028): its config and hash, the
 * dataset version and the checksum verified when it read the data, the
 * commit and whether the tree was dirty, the model, the seed, the policy
 * band and the code fingerprint. Hashes are shown whole: another checkout
 * compares them.
 */

const TERM = "text-muted-foreground";
const HASH = "break-all font-mono text-xs leading-5";

function Entry({
  term,
  children,
  testId,
  className,
}: {
  term: string;
  children: ReactNode;
  testId?: string;
  className?: string;
}) {
  return (
    <div className="contents">
      <dt className={TERM}>{term}</dt>
      <dd className={className} data-testid={testId}>
        {children}
      </dd>
    </div>
  );
}

type Run = ExperimentRunDetailOut;

function ConfigEntries({ run }: { run: Run }) {
  if (!run.config_path) {
    return (
      <Entry term="Config" testId="run-config-path">
        None: saved by <span className="font-mono text-xs">manage.py eval</span>{" "}
        or imported, so it can never be a final run
      </Entry>
    );
  }
  return (
    <>
      <Entry term="Config" testId="run-config-path" className={HASH}>
        {run.config_path}
      </Entry>
      <Entry term="Config SHA-256" testId="run-config-sha256" className={HASH}>
        {run.config_sha256 || NOT_RECORDED}
      </Entry>
    </>
  );
}

function DataEntries({ run }: { run: Run }) {
  const version = run.data_version;
  return (
    <>
      <Entry term="Dataset version" testId="run-dataset-version">
        <span className="inline-flex flex-wrap items-center gap-2">
          {version ? (
            <Link className="underline" href={versionHref(version.id)}>
              {runDataLabel(run)}
            </Link>
          ) : (
            runDataLabel(run)
          )}
          {version?.provisional ? <ProvisionalBadge /> : null}
        </span>
      </Entry>
      <Entry term="Split" testId="run-split">
        {splitName(run.split)}
      </Entry>
      <Entry term="Checksum" testId="run-data-sha256" className={HASH}>
        {run.data_sha256 || NOT_RECORDED}
      </Entry>
      {version &&
      run.data_sha256 &&
      version.content_sha256 !== run.data_sha256 ? (
        <Entry term="Version holds" className={HASH}>
          {version.content_sha256}
        </Entry>
      ) : null}
    </>
  );
}

/**
 * The bundle a run scored, checksummed as the worker verifies it: what binds
 * an evaluation of a trained model to its bytes (ADR-0030).
 */
function bundleOf(run: Run): string | null {
  const sha = run.artifacts.bundle_sha256;
  return typeof sha === "string" && sha !== "" ? sha : null;
}

function ModelEntries({ run }: { run: Run }) {
  const model = run.registered_model;
  const bundle = bundleOf(run);
  return (
    <>
      <Entry term="Model" testId="run-model">
        {model ? (
          <Link className="underline" href={modelHref(model.id)}>
            {modelName(model)}
          </Link>
        ) : (
          <span className="font-mono text-xs">
            {[run.model_name, run.model_version].filter(Boolean).join(" ")}
          </span>
        )}
        {model ? null : (
          <span className="block text-xs text-muted-foreground">
            Not registered: a model trained in process (a train run without
            --register), or a Phase 1 label
          </span>
        )}
      </Entry>
      {bundle ? (
        <Entry
          term="Bundle SHA-256"
          testId="run-bundle-sha256"
          className={HASH}
        >
          {bundle}
        </Entry>
      ) : null}
      {run.prompt_style ? (
        <Entry term="Prompt style" className="font-mono text-xs leading-5">
          {run.prompt_style}
        </Entry>
      ) : null}
      <Entry term="Seed" testId="run-seed" className="tabular-nums">
        {run.seed ?? NOT_RECORDED}
      </Entry>
    </>
  );
}

function PolicyEntry({ run }: { run: Run }) {
  const { threshold, review_low: low, review_high: high } = run.params;
  if (
    typeof threshold !== "number" ||
    typeof low !== "number" ||
    typeof high !== "number"
  ) {
    return null;
  }
  return (
    <Entry term="Policy band" className="tabular-nums">
      threshold {threshold}, review {low} – {high}
    </Entry>
  );
}

export function RunProvenanceCard({ run }: { run: Run }) {
  const fingerprint = codeFingerprint(run.environment);
  const environment = plainEntries(run.environment).filter(
    ([key]) => key !== "code_fingerprint",
  );
  return (
    <Card data-testid="run-provenance">
      <CardHeader>
        <CardTitle>Provenance</CardTitle>
        <CardDescription>
          What the numbers below were computed from. A run is evidence: it is
          never changed once recorded.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid grid-cols-[9rem_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">
          <ConfigEntries run={run} />
          {run.config_key ? (
            <Entry term="Config key" className={HASH}>
              {run.config_key}
            </Entry>
          ) : null}
          <DataEntries run={run} />
          <Entry term="Commit" testId="run-commit">
            <span className={HASH}>{run.commit || NOT_RECORDED}</span>
            <span
              className="block text-xs text-muted-foreground"
              data-testid="run-tree"
            >
              {treeText(run.dirty)}
            </span>
          </Entry>
          <ModelEntries run={run} />
          <PolicyEntry run={run} />
          <Entry term="Code fingerprint" testId="run-code-fingerprint">
            {fingerprint.length === 0 ? (
              NOT_RECORDED
            ) : (
              <span className="block space-y-0.5">
                {fingerprint.map(([path, hash]) => (
                  <span key={path} className="block">
                    <span className="font-mono text-xs text-muted-foreground">
                      {path}
                    </span>{" "}
                    <span className={HASH}>{hash}</span>
                  </span>
                ))}
              </span>
            )}
          </Entry>
          <Entry term="Owner">
            {run.is_project
              ? "The project: readable by every organization's researchers"
              : "Your organization"}
          </Entry>
          <Entry term="Recorded">
            {formatDate(run.created_at)}
            {run.duration_ms === null
              ? ""
              : ` · took ${(run.duration_ms / 1000).toLocaleString("en", { maximumFractionDigits: 1 })} s`}
          </Entry>
        </dl>
        {environment.length > 0 ? (
          <details className="text-sm" data-testid="run-environment">
            <summary className="cursor-pointer text-muted-foreground">
              Environment: Python, packages and machine
            </summary>
            <dl className="mt-2 grid grid-cols-[9rem_minmax(0,1fr)] gap-x-4 gap-y-1">
              {environment.map(([key, value]) => (
                <Entry key={key} term={key} className={HASH}>
                  {value}
                </Entry>
              ))}
            </dl>
          </details>
        ) : null}
      </CardContent>
    </Card>
  );
}
