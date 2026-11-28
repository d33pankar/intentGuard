import type { Metadata } from "next";
import { CreateOrgForm } from "@/components/org/create-org-form";

export const metadata: Metadata = { title: "Create organization" };

export default function NewOrgPage() {
  return (
    <div className="w-full max-w-sm space-y-6 rounded-xl border bg-card p-6 shadow-sm">
      <div className="space-y-1 text-center">
        <h1 className="font-heading text-2xl font-semibold tracking-tight">
          Create your organization
        </h1>
        <p className="text-sm text-muted-foreground">
          You are not a member of any organization yet.
        </p>
      </div>
      <CreateOrgForm />
    </div>
  );
}
