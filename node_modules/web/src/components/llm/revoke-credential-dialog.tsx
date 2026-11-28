"use client";

import { llmCredentialsRevokeMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useActionDialog } from "@/components/batches/use-action-dialog";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { invalidateAfter } from "@/lib/api/invalidate";
import { revokeRefusal } from "@/lib/llm";

/**
 * Revoke a credential for good, after asking (ADR-0036): the API empties
 * its sealed secret and keeps the row, and every later call through it is
 * refused, the LLM scorers made from it included. A revoked credential is
 * never made active again: the endpoint needs a new one. The rest is
 * `useActionDialog`'s.
 */
export function RevokeCredentialDialog({
  credentialId,
  label,
}: {
  credentialId: string;
  label: string;
}) {
  const queryClient = useQueryClient();
  const revoke = useMutation({
    ...llmCredentialsRevokeMutation(),
    onSuccess: () => {
      void invalidateAfter(queryClient, "llmCredentialRevoked");
    },
    onError: () => {
      void invalidateAfter(queryClient, "llmCredentialRefused");
    },
  });
  const dialog = useActionDialog({
    pending: revoke.isPending,
    onOpen: () => revoke.reset(),
  });
  const confirm = () =>
    dialog.once((settled) =>
      revoke.mutate(
        { path: { credential_id: credentialId } },
        {
          onSuccess: dialog.succeeded,
          onError: (error) => dialog.setNotice(revokeRefusal(error)),
          onSettled: settled,
        },
      ),
    );

  return (
    <>
      <Button
        ref={dialog.trigger}
        type="button"
        variant="outline"
        size="sm"
        aria-label={`Revoke ${label}`}
        onClick={() => dialog.onOpenChange(true)}
      >
        Revoke
      </Button>
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="sm:max-w-md"
          data-testid="revoke-credential-dialog"
          initialFocus={dialog.dismiss}
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>Revoke {label}?</DialogTitle>
            <DialogDescription>This cannot be undone.</DialogDescription>
          </DialogHeader>
          <ul className="list-disc space-y-1 pl-5 text-sm">
            <li>
              Its secret is erased from the server, and every call through it is
              refused from now on, the LLM scorers made from it included.
            </li>
            <li>
              It stays in the list as revoked, for the record, and is never
              active again: to use the endpoint again, add a new credential.
            </li>
          </ul>
          <output
            className="min-h-4 text-sm text-destructive"
            data-testid="revoke-credential-notice"
          >
            {dialog.notice}
          </output>
          <DialogFooter>
            <DialogClose
              ref={dialog.dismiss}
              render={
                <Button
                  type="button"
                  variant="outline"
                  disabled={revoke.isPending}
                />
              }
            >
              Keep it
            </DialogClose>
            <Button
              type="button"
              variant="destructive"
              onClick={confirm}
              disabled={revoke.isPending}
            >
              {revoke.isPending ? "Revoking…" : "Revoke credential"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
