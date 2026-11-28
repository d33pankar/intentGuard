"use client";

import { llmCredentialsTestMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { invalidateAfter } from "@/lib/api/invalidate";
import { testRefusal, testResultText } from "@/lib/llm";

interface Result {
  /** The call's outcome, or "refused" when nothing was sent. */
  state: string;
  text: string;
}

/**
 * Send the credential's test (ADR-0036): one fixed, invented sentence, so
 * it needs no consent, but it meets the allowlist and the daily cap and
 * counts as a call. The answer says how the call ended, how long it took
 * and the provider's HTTP status; a refusal before the call says why
 * nothing was sent. Either way the list is read again (today's calls, the
 * last error).
 */
export function CredentialTest({
  credentialId,
  label,
}: {
  credentialId: string;
  label: string;
}) {
  const queryClient = useQueryClient();
  const [result, setResult] = useState<Result | null>(null);
  const test = useMutation({
    ...llmCredentialsTestMutation(),
    onSuccess: (data) => {
      const answer = data.data;
      setResult(
        answer
          ? { state: answer.outcome, text: testResultText(answer) }
          : { state: "error", text: "The test gave no answer." },
      );
      void invalidateAfter(queryClient, "llmCredentialTested");
    },
    onError: (error) => {
      setResult({ state: "refused", text: testRefusal(error) });
      void invalidateAfter(queryClient, "llmCredentialRefused");
    },
  });
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button
        type="button"
        variant="outline"
        size="sm"
        aria-label={`Test ${label}`}
        disabled={test.isPending}
        onClick={() => {
          setResult(null);
          test.mutate({ path: { credential_id: credentialId } });
        }}
      >
        {test.isPending ? "Testing…" : "Test"}
      </Button>
      <output
        className={
          result && result.state !== "ok"
            ? "text-sm text-destructive"
            : "text-sm text-muted-foreground"
        }
        data-testid="llm-test-result"
        data-outcome={result?.state}
      >
        {result?.text}
      </output>
    </div>
  );
}
