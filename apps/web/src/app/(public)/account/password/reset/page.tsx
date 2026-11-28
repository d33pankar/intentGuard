import type { Metadata } from "next";
import { RequestPasswordResetForm } from "@/components/auth/password-reset-forms";

export const metadata: Metadata = { title: "Reset password" };

export default function PasswordResetPage() {
  return (
    <main className="flex flex-1 items-center justify-center px-4 py-12">
      <div className="w-full max-w-sm space-y-4 rounded-xl border bg-card p-6 shadow-sm">
        <h1 className="text-center font-heading text-2xl font-semibold tracking-tight">
          Reset password
        </h1>
        <RequestPasswordResetForm />
      </div>
    </main>
  );
}
