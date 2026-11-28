"use client";

import { orgsUpdateMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { type ReactNode, useEffect, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldLabel,
} from "@/components/ui/field";
import { Switch } from "@/components/ui/switch";
import { problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { BATCH_MAX_MIB } from "@/lib/batches";
import { COPIED_NOTICE_MS } from "@/lib/inbox";
import { InboxFiles } from "./inbox-files";
import { InboxScan } from "./inbox-scan";
import { useScanWatch } from "./use-scan-watch";

const SAVED = {
  on: "The inbox is on: it is scanned on its schedule.",
  off: "The inbox is off: it is not scanned.",
} as const;

interface InboxSettingProps {
  /** Whether scans read the organization's inbox. */
  inboxEnabled: boolean;
  /** Where files go: `inbox/<organization id>/` in the object store. */
  inboxPrefix: string;
  /** When the inbox was last scanned, or null. */
  inboxScannedAt: string | null;
  canManage: boolean;
}

/**
 * Inbox discovery (ADR-0027): files dropped under the organization's prefix
 * in its object store are scanned on a schedule and ingested as batches,
 * each version of a file once. Owners and admins turn it on and off and ask
 * for a scan now; every member sees where files go, the last scan, and the
 * latest files with what became of each.
 */
export function InboxSetting({
  inboxEnabled,
  inboxPrefix,
  inboxScannedAt,
  canManage,
}: InboxSettingProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const switchId = useId();
  const watch = useScanWatch();
  const [enabled, setEnabled] = useState(inboxEnabled);
  // The page's word wins when it changes (a refresh after another member
  // turned the inbox on or off): the switch follows it.
  const [seen, setSeen] = useState(inboxEnabled);
  if (seen !== inboxEnabled) {
    setSeen(inboxEnabled);
    setEnabled(inboxEnabled);
  }
  const [saved, setSaved] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);

  const update = useMutation({
    ...orgsUpdateMutation(),
    onSuccess: (answer, { body }) => {
      const on = answer.data?.inbox_enabled ?? body.inbox_enabled === true;
      setEnabled(on);
      setSaved(on ? SAVED.on : SAVED.off);
      if (!on) {
        watch.stop();
      }
      invalidateAfter(queryClient, "organizationUpdated");
      router.refresh();
    },
    onError: (error) => setFailure(problemMessage(error)),
  });
  const inboxTurnedOff = (message: string) => {
    setEnabled(false);
    setSaved(null);
    setFailure(message);
    watch.stop();
    router.refresh();
  };

  return (
    <Card data-testid="inbox-setting">
      <CardHeader>
        <CardTitle>Inbox</CardTitle>
        <CardDescription>
          While the inbox is on, files dropped into it are scanned on its
          schedule (hourly unless your operator changed it) and ingested as
          batches, without anyone uploading them.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="space-y-2">
          <Field orientation="horizontal">
            <Switch
              id={switchId}
              checked={enabled}
              onCheckedChange={(checked) => {
                setSaved(null);
                setFailure(null);
                update.mutate({ body: { inbox_enabled: checked } });
              }}
              disabled={!canManage || update.isPending}
            />
            <FieldContent>
              <FieldLabel htmlFor={switchId}>Scan the inbox</FieldLabel>
              <FieldDescription>
                {canManage
                  ? "While it is on, the inbox is scanned on its schedule, and at once when asked."
                  : "Owners and admins turn the inbox on and off, and ask for a scan."}
              </FieldDescription>
            </FieldContent>
          </Field>
          <output
            className="block min-h-4 text-xs text-muted-foreground"
            data-testid="inbox-saved"
          >
            {saved}
          </output>
          {failure ? (
            <p
              className="text-sm text-destructive"
              role="alert"
              data-testid="inbox-error"
            >
              {failure}
            </p>
          ) : null}
        </div>

        <DropInstructions prefix={inboxPrefix} />

        {/* A new switch position starts the scan row afresh: an earlier answer is not news. */}
        <InboxScan
          key={enabled ? "on" : "off"}
          scannedAt={inboxScannedAt}
          canScan={canManage && enabled}
          watch={watch}
          onInboxOff={inboxTurnedOff}
        />

        <InboxFiles watching={watch.watching} />
      </CardContent>
    </Card>
  );
}

function Code({ children }: { children: ReactNode }) {
  return (
    <code className="rounded-sm bg-muted px-1 py-0.5 font-mono text-[0.85em] text-foreground">
      {children}
    </code>
  );
}

/** Where to drop files, and what a scan takes from there. */
function DropInstructions({ prefix }: { prefix: string }) {
  return (
    <>
      <div className="space-y-1.5 text-sm">
        <p className="font-medium">Where to drop files</p>
        <p className="text-muted-foreground">
          Under this prefix in the organization&apos;s object store (its folder,
          or its S3 bucket):
        </p>
        <PrefixLine prefix={prefix} />
      </div>

      <div className="space-y-1.5 text-sm">
        <p className="font-medium">What a scan takes</p>
        <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
          <li>
            <Code>.jsonl</Code> and <Code>.csv</Code> files in import format v1,
            as a batch upload reads them, and <Code>.zip</Code> archives of{" "}
            <Code>.txt</Code> transcripts and <Code>.eml</Code> emails: each
            file is a batch.
          </li>
          <li>
            Loose <Code>.txt</Code> transcripts, read from their header block,
            and loose <Code>.eml</Code> emails, read for the customer&apos;s
            reply, its sender and its date: one batch for all those a scan
            finds.
          </li>
          <li>
            A file changed in the last minute waits for the next scan, and each
            version of a file is ingested once. Other types and files over{" "}
            {BATCH_MAX_MIB} MiB are skipped.
          </li>
          <li>
            Scans never move or delete a file; retention removes them after the
            organization&apos;s window.
          </li>
        </ul>
      </div>
    </>
  );
}

/** The prefix, and a button that copies it. */
function PrefixLine({ prefix }: { prefix: string }) {
  const [copied, setCopied] = useState<"copied" | "failed" | null>(null);
  useEffect(() => {
    if (copied !== "copied") {
      return;
    }
    const timer = setTimeout(() => setCopied(null), COPIED_NOTICE_MS);
    return () => clearTimeout(timer);
  }, [copied]);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(prefix);
      setCopied("copied");
    } catch {
      setCopied("failed");
    }
  };
  return (
    <div className="flex flex-wrap items-center gap-2">
      <code
        className="rounded-sm bg-muted px-1.5 py-0.5 font-mono text-xs text-foreground break-all"
        data-testid="inbox-prefix"
      >
        {prefix}
      </code>
      <Button variant="outline" size="xs" onClick={copy}>
        Copy
      </Button>
      <output className="text-xs text-muted-foreground">
        {copied === "copied"
          ? "Copied."
          : copied === "failed"
            ? "Could not copy: select the prefix instead."
            : null}
      </output>
    </div>
  );
}
