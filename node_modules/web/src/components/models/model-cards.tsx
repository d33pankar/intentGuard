import type {
  LlmModelOut,
  ModelVersionDetailOut,
} from "@intentguard/api-client";
import Link from "next/link";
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
import { runHref } from "@/lib/experiments/routes";
import { formatDate } from "@/lib/format";
import { LLM_PROVIDERS_HREF, providerLabel } from "@/lib/llm";
import {
  headlineFigures,
  metricsSource,
  plainEntries,
} from "@/lib/model-metrics";
import {
  familyLabel,
  formatBytes,
  modelOwnerLabel,
  shortId,
} from "@/lib/models";

/*
 * The cards of a model version's page (ADR-0030): what it is and where its
 * bundle is, the headline figures of the run that measured it, and the
 * configuration it was trained with.
 */

const TERM = "text-muted-foreground";

/** What the version is made of, in a sentence: a bundle, a provider's model, or this build's code. */
function artifactText(model: ModelVersionDetailOut): string {
  if (model.llm) {
    return "An LLM scorer: a provider's model answers through your organization's credential, with this build's prompt. No bundle; no text leaves without an owner's consent to its host.";
  }
  return model.artifact_sha256 !== ""
    ? "Registered from a bundle; the worker verifies its SHA-256 before every first use."
    : "A built-in: its scorer is this build's code, with no bundle.";
}

/**
 * An `llm` version's provider, host, the provider's model id and the prompt
 * version it was registered with (ADR-0036), linked to the settings that
 * hold its credential.
 */
function LlmFields({ llm }: { llm: LlmModelOut }) {
  return (
    <>
      <dt className={TERM}>Provider</dt>
      <dd data-testid="model-llm-provider">{providerLabel(llm.provider)}</dd>
      <dt className={TERM}>Host</dt>
      <dd
        className="break-all font-mono text-xs leading-5"
        data-testid="model-llm-host"
      >
        {llm.host}
      </dd>
      <dt className={TERM}>Model id</dt>
      <dd
        className="break-all font-mono text-xs leading-5"
        data-testid="model-llm-model"
      >
        {llm.model}
      </dd>
      <dt className={TERM}>Prompt version</dt>
      <dd
        className="font-mono text-xs leading-5"
        data-testid="model-llm-prompt"
      >
        {llm.prompt_version}
      </dd>
      <dt className={TERM}>Credential</dt>
      <dd>
        <Link className="underline" href={LLM_PROVIDERS_HREF}>
          Settings, LLM providers
        </Link>
      </dd>
    </>
  );
}

/** The version, its owner and its bundle: the checksum whole, as another checkout compares it. */
export function ArtifactCard({ model }: { model: ModelVersionDetailOut }) {
  const bundled = model.artifact_sha256 !== "";
  return (
    <Card data-testid="model-artifact">
      <CardHeader>
        <CardTitle>Version</CardTitle>
        <CardDescription>{artifactText(model)}</CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
          <dt className={TERM}>Name</dt>
          <dd className="font-mono text-xs leading-5">{model.name}</dd>
          <dt className={TERM}>Version</dt>
          <dd className="font-mono text-xs leading-5">{model.version}</dd>
          <dt className={TERM}>Family</dt>
          <dd>{familyLabel(model.family)}</dd>
          <dt className={TERM}>Owner</dt>
          <dd data-testid="model-owner">{modelOwnerLabel(model)}</dd>
          <dt className={TERM}>Registered</dt>
          <dd>
            {formatDate(model.created_at)}
            {model.created_by ? ` · ${model.created_by.email}` : ""}
          </dd>
          {bundled ? (
            <>
              <dt className={TERM}>SHA-256</dt>
              <dd
                className="break-all font-mono text-xs leading-5"
                data-testid="model-checksum"
              >
                {model.artifact_sha256}
              </dd>
              <dt className={TERM}>Size</dt>
              <dd>{formatBytes(model.artifact_size)}</dd>
            </>
          ) : null}
          {model.llm ? <LlmFields llm={model.llm} /> : null}
          {model.base_model ? (
            <>
              <dt className={TERM}>Base model</dt>
              <dd className="break-all font-mono text-xs leading-5">
                {model.base_model}
              </dd>
            </>
          ) : null}
          {model.prompt_styles.length > 0 ? (
            <>
              <dt className={TERM}>Prompt styles</dt>
              <dd>
                {model.prompt_styles.join(", ")}
                {model.default_prompt_style
                  ? ` (default ${model.default_prompt_style})`
                  : ""}
              </dd>
            </>
          ) : null}
          <dt className={TERM}>Calibrated</dt>
          <dd data-testid="model-calibrated">
            {model.calibrated ? "Yes, for its default prompt style" : "No"}
          </dd>
        </dl>
        {model.description ? (
          <p className="mt-3 text-sm text-muted-foreground">
            {model.description}
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

/**
 * Where the figures come from: the data they scored, and the run, linked
 * to its page for a member who reads runs (`research.manage`).
 */
function SourceText({
  metrics,
  canReadRuns,
}: {
  metrics: unknown;
  canReadRuns: boolean;
}) {
  const source = metricsSource(metrics);
  const parts: string[] = [];
  if (source.dataset) {
    parts.push(
      `${source.dataset}${source.datasetVersion ? ` v${source.datasetVersion}` : ""}`,
    );
  }
  if (source.split) {
    parts.push(`${source.split} split`);
  }
  if (parts.length === 0 && !source.runId) {
    return <>The headline figures of the run that measured it.</>;
  }
  const run = source.runId ? (
    canReadRuns ? (
      <Link
        className="underline"
        href={runHref(source.runId)}
        data-testid="model-metrics-run"
      >
        run {shortId(source.runId)}
      </Link>
    ) : (
      <span title={source.runId}>run {shortId(source.runId)}</span>
    )
  ) : null;
  return (
    <>
      The headline figures of the run that measured it: {parts.join(" · ")}
      {parts.length > 0 && run ? " · " : ""}
      {run}.
    </>
  );
}

/** The headline figures of the run that measured the version, with their 95% intervals. */
export function MetricsCard({
  model,
  canReadRuns = false,
}: {
  model: ModelVersionDetailOut;
  canReadRuns?: boolean;
}) {
  const figures = headlineFigures(model.metrics);
  return (
    <Card data-testid="model-metrics">
      <CardHeader>
        <CardTitle>Metrics</CardTitle>
        <CardDescription>
          <SourceText metrics={model.metrics} canReadRuns={canReadRuns} />
        </CardDescription>
      </CardHeader>
      <CardContent>
        {figures.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No figures recorded with this version.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Figure</TableHead>
                <TableHead className="text-right">Value</TableHead>
                <TableHead className="text-right">95% interval</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {figures.map((figure) => (
                <TableRow key={figure.key} data-testid={`metric-${figure.key}`}>
                  <TableCell>{figure.label}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {figure.value}
                  </TableCell>
                  <TableCell className="text-right text-muted-foreground tabular-nums">
                    {figure.interval ?? "—"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}

/** The training configuration and data version, as plain values. */
export function ConfigCard({ model }: { model: ModelVersionDetailOut }) {
  const entries = plainEntries(model.config);
  return (
    <Card data-testid="model-config">
      <CardHeader>
        <CardTitle>Configuration</CardTitle>
        <CardDescription>
          How the version was trained, and on which data.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {entries.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No training configuration recorded.
          </p>
        ) : (
          <dl className="grid grid-cols-[10rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
            {entries.map(([key, value]) => (
              <div key={key} className="contents">
                <dt className="truncate text-muted-foreground" title={key}>
                  {key}
                </dt>
                <dd className="break-all font-mono text-xs leading-5">
                  {value}
                </dd>
              </div>
            ))}
          </dl>
        )}
      </CardContent>
    </Card>
  );
}
