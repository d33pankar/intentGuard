import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { LoginForm } from "@/components/auth/login-form";
import { ApiStatus } from "@/components/system/api-status";
import { safeNext } from "@/lib/safe-next";
import { getSession } from "@/lib/session";

export const metadata: Metadata = { title: "Sign in" };

/**
 * The form for a signed-out visitor. A signed-in one goes straight to where
 * signing in would have taken them: posting the form while signed in answers
 * 409, which the form treats as success but the browser logs as an error.
 */
async function SignInOrContinue({
  searchParams,
}: {
  searchParams: PageProps<"/login">["searchParams"];
}) {
  const me = await getSession();
  if (me) {
    const { next } = await searchParams;
    redirect(safeNext(typeof next === "string" ? next : null));
  }
  return <LoginForm />;
}

function FormSkeleton() {
  return (
    <div className="space-y-4" aria-hidden="true">
      <div className="h-14 rounded-md bg-muted" />
      <div className="h-14 rounded-md bg-muted" />
      <div className="h-8 rounded-md bg-muted" />
    </div>
  );
}

export default function LoginPage({ searchParams }: PageProps<"/login">) {
  return (
    <main className="flex flex-1 items-center justify-center px-4 py-12">
      <div className="w-full max-w-sm space-y-6 rounded-xl border bg-card p-6 shadow-sm">
        <div className="space-y-1 text-center">
          <p className="text-xs font-semibold uppercase tracking-widest text-brand-sky">
            IntentGuard
          </p>
          <h1 className="font-heading text-2xl font-semibold tracking-tight">
            Sign in
          </h1>
          <p className="text-sm text-muted-foreground">
            Understand intent. Make smarter outreach decisions.
          </p>
        </div>
        <Suspense fallback={<FormSkeleton />}>
          <SignInOrContinue searchParams={searchParams} />
        </Suspense>
        <Suspense
          fallback={
            <p
              data-testid="api-status-pending"
              className="text-center text-xs text-muted-foreground"
            >
              Checking API…
            </p>
          }
        >
          <ApiStatus />
        </Suspense>
      </div>
    </main>
  );
}
