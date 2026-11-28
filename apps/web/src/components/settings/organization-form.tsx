"use client";

import { orgsUpdateMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";

export function OrganizationForm({
  name,
  slug,
  defaultRegion,
  canManage,
}: {
  name: string;
  slug: string;
  defaultRegion: string;
  canManage: boolean;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [value, setValue] = useState(name);
  const [region, setRegion] = useState(defaultRegion);
  const [notice, setNotice] = useState<string | null>(null);
  const id = useId();
  const regionId = useId();
  const update = useMutation({
    ...orgsUpdateMutation(),
    onSuccess: () => {
      setNotice("Saved.");
      invalidateAfter(queryClient, "organizationUpdated");
      router.refresh();
    },
    onError: (e) => setNotice(problemMessage(e)),
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Organization</CardTitle>
        <CardDescription>
          Slug: {slug}. Phone numbers without a country code are read as numbers
          of the phone region.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          className="flex flex-col gap-3 sm:flex-row sm:items-end"
          onSubmit={(e) => {
            e.preventDefault();
            update.mutate({ body: { name: value, default_region: region } });
          }}
        >
          <Field className="sm:flex-1">
            <FieldLabel htmlFor={id}>Name</FieldLabel>
            <Input
              id={id}
              value={value}
              onChange={(e) => setValue(e.target.value)}
              disabled={!canManage}
            />
          </Field>
          <Field className="sm:w-32">
            <FieldLabel htmlFor={regionId}>Phone region</FieldLabel>
            <Input
              id={regionId}
              className="font-mono uppercase"
              value={region}
              maxLength={2}
              pattern="[A-Z]{2}"
              title="Two-letter country code, e.g. IN or US"
              onChange={(e) => setRegion(e.target.value.toUpperCase())}
              disabled={!canManage}
            />
          </Field>
          <Button type="submit" disabled={!canManage || update.isPending}>
            Save
          </Button>
        </form>
        <output className="block mt-2 min-h-4 text-xs text-muted-foreground">
          {notice}
        </output>
      </CardContent>
    </Card>
  );
}
