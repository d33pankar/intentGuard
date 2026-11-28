import type { Metadata } from "next";
import { Suspense } from "react";
import { DatasetsPanel } from "@/components/datasets/datasets-panel";
import { PageHeader } from "@/components/layout/page-header";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Datasets" };

/** Annotators read the tasks; research managers also start them and read the datasets. */
async function Datasets() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <DatasetsPanel
      canAnnotate={can(role, "datasets.annotate")}
      canManage={can(role, "research.manage")}
    />
  );
}

export default function DatasetsPage() {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        title="Datasets"
        description="Annotation tasks, where two people label each communication blind, and the dataset versions cut from them."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Datasets />
      </Suspense>
    </div>
  );
}
