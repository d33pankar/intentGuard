"use client";

import {
  apiKeysCreateMutation,
  apiKeysListOptions,
  apiKeysRevokeMutation,
} from "@intentguard/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";

export function ApiKeysPanel({ canManage }: { canManage: boolean }) {
  const queryClient = useQueryClient();
  // Listing keys needs api_keys.manage, like creating and revoking them, so
  // the list is only requested for a member the API would show it to.
  const keys = useQuery({ ...apiKeysListOptions(), enabled: canManage });
  const [name, setName] = useState("");
  const [secret, setSecret] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const nameId = useId();
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: apiKeysListOptions().queryKey });
    invalidateAfter(queryClient, "apiKeyChanged");
  };
  const create = useMutation({
    ...apiKeysCreateMutation(),
    onSuccess: (data) => {
      setSecret(data.data?.secret ?? null);
      setName("");
      setNotice(null);
      refresh();
    },
    onError: (error) => setNotice(problemMessage(error)),
  });
  const revoke = useMutation({
    ...apiKeysRevokeMutation(),
    onSuccess: refresh,
    onError: (e) => setNotice(problemMessage(e)),
  });

  if (!canManage) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>API keys</CardTitle>
          <CardDescription>Keys for integrations and the SDK.</CardDescription>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground">
            API keys are managed by owners and admins. Ask one of them if an
            integration needs a key.
          </p>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Create an API key</CardTitle>
          <CardDescription>
            Send it as{" "}
            <code className="rounded-sm bg-muted px-1 py-0.5 font-mono text-[0.85em] text-foreground">
              Authorization: Bearer ig_…
            </code>
            . The secret is shown once.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <form
            className="flex flex-col gap-3 sm:flex-row sm:items-end"
            onSubmit={(e) => {
              e.preventDefault();
              create.mutate({ body: { name, scopes: [] } });
            }}
          >
            <div className="flex-1 space-y-1.5">
              <label htmlFor={nameId} className="text-sm font-medium">
                Name
              </label>
              <Input
                id={nameId}
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="CI pipeline"
              />
            </div>
            <Button type="submit" disabled={create.isPending}>
              Create key
            </Button>
          </form>
          {secret ? (
            <div className="rounded-md border bg-muted p-3 text-sm">
              <p className="mb-1 font-medium">
                Copy this secret now. It will not be shown again.
              </p>
              <code
                className="break-all font-mono text-xs"
                data-testid="api-key-secret"
              >
                {secret}
              </code>
            </div>
          ) : null}
          <output className="block min-h-4 text-xs text-destructive">
            {notice}
          </output>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>API keys</CardTitle>
          <CardDescription>Keys for integrations and the SDK.</CardDescription>
        </CardHeader>
        <CardContent>
          {keys.isPending ? (
            <p className="text-sm text-muted-foreground">Loading…</p>
          ) : null}
          <ul className="divide-y" data-testid="api-keys-list">
            {(keys.data?.data ?? []).map((k) => (
              <li
                key={k.id}
                className="flex items-center justify-between gap-4 py-3 text-sm"
              >
                <div>
                  <p className="font-medium">
                    {k.name}{" "}
                    <span className="font-mono text-xs text-muted-foreground">
                      ig_{k.prefix}_…
                    </span>
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {k.revoked_at
                      ? "Revoked"
                      : k.last_used_at
                        ? `Last used ${new Date(k.last_used_at).toLocaleString()}`
                        : "Never used"}
                  </p>
                </div>
                {!k.revoked_at ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() =>
                      revoke.mutate({ path: { api_key_id: k.id } })
                    }
                  >
                    Revoke
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}
