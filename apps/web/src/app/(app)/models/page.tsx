import type { Metadata } from "next";
import { PageHeader } from "@/components/layout/page-header";
import { ModelsPanel } from "@/components/models/models-panel";

export const metadata: Metadata = { title: "Models" };

/** Every member reads the models; promotion happens on a version's own page. */
export default function ModelsPage() {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        title="Models"
        description="The built-in models, the project's trained models and your organization's own versions, with their status."
      />
      <ModelsPanel />
    </div>
  );
}
