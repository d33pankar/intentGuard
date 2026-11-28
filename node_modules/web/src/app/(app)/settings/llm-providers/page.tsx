import type { Metadata } from "next";
import { Suspense } from "react";
import { LlmProvidersPanel } from "@/components/llm/llm-providers-panel";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "LLM providers" };

/**
 * The organization's LLM provider credentials and each host's consent
 * (ADR-0036): owners and admins manage credentials (`credentials.manage`),
 * owners consent (`egress.consent`), and a research manager among them
 * registers an LLM scorer from a credential (`research.manage`).
 */
async function Providers() {
  const me = await requireSession();
  const active = activeMembership(me);
  const role = active?.role;
  return (
    <LlmProvidersPanel
      canManage={can(role, "credentials.manage")}
      canConsent={can(role, "egress.consent")}
      canRegisterScorer={can(role, "research.manage")}
      slug={active?.org.slug ?? ""}
    />
  );
}

export default function LlmProvidersPage() {
  return (
    <Suspense
      fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
    >
      <Providers />
    </Suspense>
  );
}
