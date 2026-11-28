import type { Metadata } from "next";
import { Suspense } from "react";
import { AcceptInvitationForm } from "@/components/auth/accept-invitation-form";
import { lookupInvitation } from "@/lib/api/invitations";

export const metadata: Metadata = { title: "Accept invitation" };

async function Invitation({
  searchParams,
}: {
  searchParams: PageProps<"/signup">["searchParams"];
}) {
  const { token } = await searchParams;
  // Next hands a repeated parameter over as an array (?token=a&token=b). No
  // invitation email links to that, so it counts as no token: nothing is
  // looked up.
  if (typeof token !== "string" || !token) {
    return (
      <p className="text-sm text-muted-foreground">
        Accounts are created by invitation. Ask an organization admin to invite
        you.
      </p>
    );
  }
  const lookup = await lookupInvitation(token);
  if (lookup.status === "unavailable") {
    // A plain link reloads the page, so the lookup runs again. It is the URL
    // the invitation email links to, token included (ADR-0015).
    return (
      <p className="text-sm text-destructive">
        We could not check this invitation just now.{" "}
        <a
          className="underline underline-offset-4 hover:text-primary"
          href={`/signup?${new URLSearchParams({ token })}`}
        >
          Try again
        </a>{" "}
        in a moment.
      </p>
    );
  }
  if (lookup.status === "refused") {
    return (
      <p className="text-sm text-destructive">
        This invitation is invalid, expired or already used.
      </p>
    );
  }
  const { invitation } = lookup;
  return (
    <>
      <p className="text-center text-sm text-muted-foreground">
        Join <strong>{invitation.org_name}</strong> as {invitation.role}.
      </p>
      <AcceptInvitationForm token={token} email={invitation.email} />
    </>
  );
}

export default function SignupPage({ searchParams }: PageProps<"/signup">) {
  return (
    <main className="flex flex-1 items-center justify-center px-4 py-12">
      <div className="w-full max-w-sm space-y-6 rounded-xl border bg-card p-6 shadow-sm">
        <div className="space-y-1 text-center">
          <p className="text-xs font-semibold uppercase tracking-widest text-brand-sky">
            IntentGuard
          </p>
          <h1 className="font-heading text-2xl font-semibold tracking-tight">
            Accept invitation
          </h1>
        </div>
        <Suspense
          fallback={
            <p className="text-sm text-muted-foreground">
              Checking invitation…
            </p>
          }
        >
          <Invitation searchParams={searchParams} />
        </Suspense>
      </div>
    </main>
  );
}
