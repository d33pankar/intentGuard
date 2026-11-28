"use client";

import {
  type ModelVersionOut,
  modelsListOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { ModelStatusPill } from "@/components/models/model-status-pill";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { problemMessage } from "@/lib/api/errors";
import { familyLabel, modelHref, modelOwnerLabel } from "@/lib/models";

function ModelRow({ model }: { model: ModelVersionOut }) {
  return (
    <TableRow data-testid="model-row" data-model={model.name}>
      <TableCell className="font-medium">
        <Link className="hover:underline" href={modelHref(model.id)}>
          {model.label || model.name}
        </Link>{" "}
        {model.is_default ? <Badge variant="secondary">default</Badge> : null}
        <span className="block font-mono text-xs font-normal text-muted-foreground">
          {model.name}
        </span>
      </TableCell>
      <TableCell className="font-mono text-xs">{model.version}</TableCell>
      <TableCell>{familyLabel(model.family)}</TableCell>
      <TableCell>
        <ModelStatusPill status={model.status} />
      </TableCell>
      <TableCell className="text-muted-foreground" data-testid="model-owner">
        {modelOwnerLabel(model)}
      </TableCell>
    </TableRow>
  );
}

/**
 * The model versions a member may read (ADR-0030): the built-ins this build
 * ships, the default first, the project's trained models (thesis models,
 * candidates no organization promotes), then the organization's own, each
 * linked to its page. A candidate is listed with the rest; it never decides until an
 * owner or an admin promotes it.
 */
export function ModelsPanel() {
  const models = useQuery(modelsListOptions());
  const rows = models.data?.data ?? [];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Model versions</CardTitle>
        <CardDescription>
          A campaign scores with the model its current policy version names,
          else the default. Your organization&apos;s versions are registered as
          candidates, from the command line or, for an LLM scorer, from a
          credential in Settings, LLM providers; a candidate is evaluated, never
          asked to decide, until it is promoted.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {models.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {models.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(models.error)}
          </p>
        ) : null}
        {models.isSuccess && rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">No models yet.</p>
        ) : null}
        {rows.length > 0 ? (
          <Table data-testid="models-table">
            <TableHeader>
              <TableRow>
                <TableHead>Model</TableHead>
                <TableHead>Version</TableHead>
                <TableHead>Family</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Owner</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((model) => (
                <ModelRow key={model.id} model={model} />
              ))}
            </TableBody>
          </Table>
        ) : null}
      </CardContent>
    </Card>
  );
}
