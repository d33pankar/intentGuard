import type { ReactNode } from "react";
import { Suspense } from "react";
import { requireSession } from "@/lib/session";

async function Guard({ children }: { children: ReactNode }) {
  await requireSession();
  return <>{children}</>;
}

export default function OnboardingLayout({
  children,
}: {
  children: ReactNode;
}) {
  return (
    <main className="flex flex-1 items-center justify-center px-4 py-12">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Guard>{children}</Guard>
      </Suspense>
    </main>
  );
}
