"use client";

import { reviewsSummaryOptions } from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import {
  BrainCircuit,
  ClipboardCheck,
  Contact,
  Database,
  FlaskConical,
  KeyRound,
  Layers,
  LayoutDashboard,
  ListChecks,
  type LucideIcon,
  MessageSquareText,
  Package,
  PhoneCall,
  Settings2,
  Upload,
  Users,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";

const REVIEW_HREF = "/review";

interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  /** Shown only to annotators and researchers (ADR-0029). */
  datasets?: true;
  /** Shown only to research managers (`research.manage`, ADR-0028). */
  research?: true;
}

const items: readonly NavItem[] = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  {
    href: "/communications/new",
    label: "Score a communication",
    icon: Upload,
  },
  { href: "/communications", label: "Communications", icon: MessageSquareText },
  { href: "/batches", label: "Batches", icon: Layers },
  { href: "/contacts", label: "Contacts", icon: PhoneCall },
  { href: "/status", label: "Customer status", icon: ListChecks },
  { href: REVIEW_HREF, label: "Review", icon: ClipboardCheck },
  { href: "/datasets", label: "Datasets", icon: Database, datasets: true },
  // The research runs behind every reported number (ADR-0028).
  {
    href: "/experiments",
    label: "Experiments",
    icon: FlaskConical,
    research: true,
  },
  // Every member reads the models; owners and admins promote them (ADR-0030).
  { href: "/models", label: "Models", icon: BrainCircuit },
  { href: "/products", label: "Products", icon: Package },
  { href: "/customers", label: "Customers", icon: Contact },
  { href: "/settings/members", label: "Members", icon: Users },
  { href: "/settings/api-keys", label: "API keys", icon: KeyRound },
  { href: "/settings/organization", label: "Organization", icon: Settings2 },
];

/** How often the sidebar asks how many items wait: other reviewers work the queue too. */
export const REVIEW_COUNTS_POLL_MS = 60_000;

export function isActive(pathname: string, href: string): boolean {
  if (href === "/communications") {
    return (
      pathname === href ||
      (pathname.startsWith(`${href}/`) && !pathname.startsWith(`${href}/new`))
    );
  }
  if (href === "/products") {
    return (
      pathname === href ||
      pathname.startsWith(`${href}/`) ||
      pathname.startsWith("/campaigns/")
    );
  }
  return pathname === href || pathname.startsWith(`${href}/`);
}

/**
 * The review item's badges: how many items wait, decisions and identity
 * conflicts together, and, when any are late, how many. Screen readers get
 * the counts as one phrase after the label.
 */
function ReviewCounts() {
  const summary = useQuery({
    ...reviewsSummaryOptions(),
    refetchInterval: REVIEW_COUNTS_POLL_MS,
  });
  const byKind = summary.data?.data;
  if (!byKind) {
    return null;
  }
  const counts = {
    open: byKind.open + byKind.conflicts_open,
    overdue: byKind.overdue + byKind.conflicts_overdue,
  };
  if (counts.open === 0) {
    return null;
  }
  const late = counts.overdue > 0;
  return (
    <>
      {" "}
      <span className="ml-auto flex items-center gap-1" aria-hidden="true">
        {late ? (
          <span
            className="rounded-full bg-brand-mist px-1.5 text-[11px] font-medium leading-5 text-brand-navy"
            data-testid="review-overdue-count"
          >
            {counts.overdue} overdue
          </span>
        ) : null}
        <span
          className="min-w-5 rounded-full bg-brand-sky px-1.5 text-center text-[11px] font-semibold leading-5 text-white tabular-nums"
          data-testid="review-open-count"
        >
          {counts.open}
        </span>
      </span>
      <span className="sr-only">
        {late
          ? `${counts.open} waiting, ${counts.overdue} overdue`
          : `${counts.open} waiting`}
      </span>
    </>
  );
}

/**
 * The main navigation. Every member gets the same links, the models
 * included (ADR-0030), except the datasets: annotation tasks and dataset
 * versions, for holders of `datasets.annotate` or `research.manage`
 * (`showDatasets`), and the experiments, the research runs, for holders of
 * `research.manage` (`showExperiments`); both decided on the server from
 * the member's role.
 */
export function SidebarNav({
  showDatasets = false,
  showExperiments = false,
}: {
  showDatasets?: boolean;
  showExperiments?: boolean;
}) {
  const pathname = usePathname();
  const shown = items.filter(
    (item) =>
      (showDatasets || !item.datasets) && (showExperiments || !item.research),
  );
  return (
    <nav className="flex flex-col gap-1 p-3" aria-label="Main">
      {shown.map(({ href, label, icon: Icon }) => {
        const active = isActive(pathname, href);
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex items-center gap-2 rounded-md px-3 py-2 text-sm text-sidebar-foreground/80 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
              active && "bg-sidebar-accent text-sidebar-accent-foreground",
            )}
          >
            <Icon className="size-4" aria-hidden="true" />
            {label}
            {href === REVIEW_HREF ? <ReviewCounts /> : null}
          </Link>
        );
      })}
    </nav>
  );
}
