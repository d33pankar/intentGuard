import type { Metadata } from "next";
import { Suspense } from "react";
import { ResetPasswordForm } from "@/components/auth/password-reset-forms";

export const metadata: Metadata = { title: "Choose a new password" };

async function ResetWithKey({ params }: { params: Promise<{ key: string }> }) {
  const { key } = await params;
  return <ResetPasswordForm resetKey={key} />;
}

export default function PasswordResetKeyPage({
  params,
}: PageProps<"/account/password/reset/key/[key]">) {
  return (
    <main className="flex flex-1 items-center justify-center px-4 py-12">
      <div className="w-full max-w-sm space-y-4 rounded-xl border bg-card p-6 shadow-sm">
        <h1 className="text-center font-heading text-2xl font-semibold tracking-tight">
          Choose a new password
        </h1>
        <Suspense
          fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
        >
          <ResetWithKey params={params} />
        </Suspense>
      </div>
    </main>
  );
}
