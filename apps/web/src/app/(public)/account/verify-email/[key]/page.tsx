import type { Metadata } from "next";
import { Suspense } from "react";
import { VerifyEmail } from "@/components/auth/verify-email";

export const metadata: Metadata = { title: "Verify email" };

async function VerifyWithKey({ params }: { params: Promise<{ key: string }> }) {
  const { key } = await params;
  return <VerifyEmail verificationKey={key} />;
}

export default function VerifyEmailPage({
  params,
}: PageProps<"/account/verify-email/[key]">) {
  return (
    <main className="flex flex-1 items-center justify-center px-4 py-12">
      <div className="w-full max-w-sm space-y-4 rounded-xl border bg-card p-6 text-center shadow-sm">
        <h1 className="font-heading text-2xl font-semibold tracking-tight">
          Verify email
        </h1>
        <Suspense
          fallback={<p className="text-sm text-muted-foreground">Verifying…</p>}
        >
          <VerifyWithKey params={params} />
        </Suspense>
      </div>
    </main>
  );
}
