"use client";

import Link from "next/link";
import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { problemMessage } from "@/lib/api/errors";
import { requestPasswordReset, resetPassword } from "@/lib/auth/api";

const LINK_CLASS = "underline underline-offset-4 hover:text-primary";

function BackToSignIn() {
  return (
    <p className="text-center text-xs text-muted-foreground">
      <Link className={LINK_CLASS} href="/login">
        Back to sign in
      </Link>
    </p>
  );
}

export function RequestPasswordResetForm() {
  const id = useId();
  const [email, setEmail] = useState("");
  const [state, setState] = useState<"idle" | "sent" | "error">("idle");
  const [message, setMessage] = useState("");
  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const result = await requestPasswordReset(email);
        // allauth answers 200 (or 401 when a reset flow is pending) without revealing whether the address exists
        if (result.ok || result.status === 401) {
          setState("sent");
          return;
        }
        setState("error");
        setMessage(problemMessage(result.error));
      }}
    >
      <div className="space-y-1.5">
        <label htmlFor={id} className="text-sm font-medium">
          Email
        </label>
        <Input
          id={id}
          type="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
      </div>
      <Button type="submit" className="w-full">
        Send reset link
      </Button>
      <output className="block min-h-4 text-center text-xs text-muted-foreground">
        {state === "sent"
          ? "If that address has an account, a reset link is on its way."
          : state === "error"
            ? message
            : ""}
      </output>
      <BackToSignIn />
    </form>
  );
}

export function ResetPasswordForm({ resetKey }: { resetKey: string }) {
  const id = useId();
  const [password, setPassword] = useState("");
  const [state, setState] = useState<"idle" | "done" | "error">("idle");
  const [message, setMessage] = useState("");
  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const result = await resetPassword(resetKey, password);
        if (result.ok || result.status === 401) {
          setState("done");
          return;
        }
        setState("error");
        setMessage(problemMessage(result.error));
      }}
    >
      <div className="space-y-1.5">
        <label htmlFor={id} className="text-sm font-medium">
          New password
        </label>
        <Input
          id={id}
          type="password"
          autoComplete="new-password"
          minLength={12}
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </div>
      <Button type="submit" className="w-full">
        Set password
      </Button>
      <output className="block min-h-4 text-center text-xs text-muted-foreground">
        {state === "done" ? (
          <>
            Password updated.{" "}
            <Link className={LINK_CLASS} href="/login">
              Sign in
            </Link>
          </>
        ) : state === "error" ? (
          message
        ) : (
          ""
        )}
      </output>
      {state === "done" ? null : <BackToSignIn />}
    </form>
  );
}
