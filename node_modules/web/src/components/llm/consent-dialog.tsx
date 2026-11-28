"use client";

import {
  type EgressConsentOut,
  egressConsentsGrantMutation,
  egressConsentsRevokeMutation,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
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
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  CONSENT_REVOKES,
  consentByline,
  consentOutdated,
  consentRefusal,
  consentStands,
  consentState,
  slugMatches,
} from "@/lib/llm";

interface ConsentDialogProps {
  host: string;
  /** The provider the host's credentials name: the grant is recorded under it. */
  provider: string;
  /** The host's newest consent row, or null when it never had one. */
  consent: EgressConsentOut | null;
  /** The organization's slug, which the owner types to consent. */
  slug: string;
  /** The statement the API grants under, shown as it is written ("" until it is read). */
  statement: string;
  /** Its version. */
  statementVersion: number;
}

/**
 * An owner's consent to send customers' words to one host (ADR-0036,
 * `egress.consent`). The dialog names the host and shows the API's consent
 * statement as it is written, in plain text: what leaves (the customer's
 * turns of each scored communication), what masking catches and what it
 * does not (names and other free-form identifiers go as spoken), that the
 * provider's own retention applies, and what a gateway host means. The
 * owner grants it by typing the organization's slug (the API checks it
 * too: 422 `slug_mismatch`). A consent given to an earlier statement no
 * longer counts (`stands` false): the dialog asks for consent again, which
 * is what happens to every host when the statement changes (version 4,
 * slice 4.11, says what a provider keeps of a batch). The grant carries the
 * provider the host's credentials name, which the API records on the row.
 *
 * Revoking is in the same dialog, with what it does: calls to the host stop
 * at once, since the worker checks consent before every call. A grant, a
 * revocation and a refusal alike mark the consents and the credentials
 * stale.
 */
export function ConsentDialog({
  host,
  provider,
  consent,
  slug,
  statement,
  statementVersion,
}: ConsentDialogProps) {
  const slugId = useId();
  const queryClient = useQueryClient();
  const [typed, setTyped] = useState("");
  const [slugError, setSlugError] = useState<string | null>(null);
  const changed = () => {
    void invalidateAfter(queryClient, "egressConsentChanged");
  };
  const stale = () => {
    void invalidateAfter(queryClient, "egressConsentRefused");
  };
  const grant = useMutation({
    ...egressConsentsGrantMutation(),
    onSuccess: changed,
    onError: stale,
  });
  const revoke = useMutation({
    ...egressConsentsRevokeMutation(),
    onSuccess: changed,
    onError: stale,
  });
  const pending = grant.isPending || revoke.isPending;
  const dialog = useActionDialog({
    pending,
    onOpen: () => {
      grant.reset();
      revoke.reset();
      setTyped("");
      setSlugError(null);
    },
  });
  const refused = (error: unknown) => {
    const refusal = consentRefusal(error);
    if (refusal.field === "slug") {
      setSlugError(refusal.message);
    } else {
      dialog.setNotice(refusal.message);
    }
  };
  // Granted under the current statement; an outdated grant asks again.
  const granted = consentStands(consent);
  const outdated = consentOutdated(consent);
  const action = granted ? "Review consent" : "Grant consent";

  return (
    <>
      <Button
        ref={dialog.trigger}
        type="button"
        variant={granted ? "outline" : "default"}
        size="sm"
        aria-label={`${action} for ${host}`}
        onClick={() => dialog.onOpenChange(true)}
      >
        {action}
      </Button>
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="sm:max-w-lg"
          data-testid="consent-dialog"
          data-state={consentState(consent)}
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>
              {granted
                ? `Consent to send text to ${host}`
                : `Send customers' words to ${host}?`}
            </DialogTitle>
            <DialogDescription>
              An owner&apos;s consent lets the LLM scorers whose credentials
              name <span className="font-mono">{host}</span> send text there.
              Statement version {statementVersion}.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 text-sm" data-testid="consent-statement">
            <p className="font-medium">What you consent to, for {host}:</p>
            {statement ? (
              <p
                className="whitespace-pre-line rounded-md border bg-muted/40 p-3"
                data-testid="consent-statement-text"
              >
                {statement}
              </p>
            ) : (
              <p
                className="text-destructive"
                data-testid="consent-no-statement"
              >
                The consent statement could not be read: reload the page to
                consent.
              </p>
            )}
            <p>{CONSENT_REVOKES}</p>
            {outdated ? (
              <p className="font-medium" data-testid="consent-outdated">
                This host&apos;s consent was given to an earlier statement, so
                it no longer counts: calls to the host are refused until an
                owner consents to this one.
              </p>
            ) : null}
            {consent ? (
              <p className="text-muted-foreground" data-testid="consent-byline">
                {consentByline(consent)}
              </p>
            ) : null}
          </div>
          {granted ? (
            <>
              <output
                className="min-h-4 text-sm text-destructive"
                data-testid="consent-notice"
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
                      disabled={pending}
                    />
                  }
                >
                  Keep consent
                </DialogClose>
                <Button
                  type="button"
                  variant="destructive"
                  disabled={pending}
                  onClick={() =>
                    dialog.once((settled) =>
                      revoke.mutate(
                        { body: { host } },
                        {
                          onSuccess: dialog.succeeded,
                          onError: refused,
                          onSettled: settled,
                        },
                      ),
                    )
                  }
                >
                  {revoke.isPending ? "Revoking…" : "Revoke consent"}
                </Button>
              </DialogFooter>
            </>
          ) : (
            <form
              onSubmit={(event) => {
                event.preventDefault();
                if (!slugMatches(typed, slug)) {
                  setSlugError(
                    `Type ${slug}, your organization's slug, to consent.`,
                  );
                  return;
                }
                setSlugError(null);
                dialog.setNotice(null);
                dialog.once((settled) =>
                  grant.mutate(
                    { body: { host, slug: typed.trim(), provider } },
                    {
                      onSuccess: dialog.succeeded,
                      onError: refused,
                      onSettled: settled,
                    },
                  ),
                );
              }}
              noValidate
              className="grid gap-4"
            >
              <Field data-invalid={slugError ? true : undefined}>
                <FieldLabel htmlFor={slugId}>
                  Type <span className="font-mono">{slug}</span> to consent
                </FieldLabel>
                <Input
                  id={slugId}
                  autoComplete="off"
                  spellCheck={false}
                  value={typed}
                  onChange={(event) => {
                    setTyped(event.target.value);
                    setSlugError(null);
                  }}
                  disabled={pending}
                  aria-invalid={slugError ? true : undefined}
                />
                <FieldDescription>
                  Your organization&apos;s slug: the consent is yours, as its
                  owner.
                </FieldDescription>
                {slugError ? <FieldError>{slugError}</FieldError> : null}
              </Field>
              <output
                className="min-h-4 text-sm text-destructive"
                data-testid="consent-notice"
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
                      disabled={pending}
                    />
                  }
                >
                  Cancel
                </DialogClose>
                <Button
                  type="submit"
                  disabled={pending || !statement || !slugMatches(typed, slug)}
                >
                  {grant.isPending ? "Granting…" : "Grant consent"}
                </Button>
              </DialogFooter>
            </form>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}
