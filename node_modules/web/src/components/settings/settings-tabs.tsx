"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { LLM_PROVIDERS_HREF } from "@/lib/llm";
import { cn } from "@/lib/utils";

const TABS = [
  { href: "/settings/members", label: "Members" },
  { href: "/settings/api-keys", label: "API keys" },
  { href: "/settings/organization", label: "Organization" },
];

const LLM_TAB = { href: LLM_PROVIDERS_HREF, label: "LLM providers" };

const AUDIT_TAB = { href: "/settings/audit", label: "Audit log" };

interface SettingsTabsProps {
  canViewAudit: boolean;
  /** Whether the member manages LLM provider credentials (`credentials.manage`). */
  canManageCredentials?: boolean;
}

/**
 * The settings sections; the LLM providers only for members who manage
 * credentials (`credentials.manage`, ADR-0036), and the audit log only for
 * members who may read it (`audit.view`).
 */
export function SettingsTabs({
  canViewAudit,
  canManageCredentials = false,
}: SettingsTabsProps) {
  const pathname = usePathname();
  const tabs = [
    ...TABS,
    ...(canManageCredentials ? [LLM_TAB] : []),
    ...(canViewAudit ? [AUDIT_TAB] : []),
  ];
  return (
    <nav className="mt-3 flex gap-1 border-b" aria-label="Settings">
      {tabs.map((t) => (
        <Link
          key={t.href}
          href={t.href}
          aria-current={pathname === t.href ? "page" : undefined}
          className={cn(
            "-mb-px border-b-2 border-transparent px-3 py-2 text-sm text-muted-foreground hover:text-foreground",
            pathname === t.href && "border-primary text-foreground",
          )}
        >
          {t.label}
        </Link>
      ))}
    </nav>
  );
}
