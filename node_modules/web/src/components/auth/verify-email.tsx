"use client";

import { useEffect, useState } from "react";
import { problemMessage } from "@/lib/api/errors";
import { verifyEmail } from "@/lib/auth/api";

export function VerifyEmail({ verificationKey }: { verificationKey: string }) {
  const [state, setState] = useState<"working" | "done" | "failed">("working");
  const [message, setMessage] = useState<string>("");
  useEffect(() => {
    verifyEmail(verificationKey).then((result) => {
      if (result.ok || result.status === 401) {
        setState("done");
        return;
      }
      setState("failed");
      setMessage(
        problemMessage(
          result.error,
          "The verification link is invalid or expired.",
        ),
      );
    });
  }, [verificationKey]);
  if (state === "working") {
    return <p className="text-sm text-muted-foreground">Verifying…</p>;
  }
  if (state === "done") {
    return (
      <output className="block text-sm">
        Your email address is verified.{" "}
        <a className="underline underline-offset-4" href="/login">
          Sign in
        </a>
      </output>
    );
  }
  return (
    <p className="text-sm text-destructive" role="alert">
      {message}
    </p>
  );
}
