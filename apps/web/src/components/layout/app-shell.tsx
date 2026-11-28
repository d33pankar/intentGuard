import { redirect } from "next/navigation";
import { Fragment, type ReactNode, Suspense } from "react";
import {
  AccountSkeleton,
  PageSkeleton,
  SidebarNavSkeleton,
} from "@/components/layout/app-shell-skeleton";
import { LogoutButton } from "@/components/layout/logout-button";
import { SidebarNav } from "@/components/layout/sidebar-nav";
import { OrgSwitcher } from "@/components/org/org-switcher";
import { can } from "@/lib/permissions";
import { activeMembership, getSession, requireSession } from "@/lib/session";

/**
 * The signed-in frame. The sidebar and the header frame read no request data,
 * so they are part of the static shell and a hard load never flashes blank.
 * Only the account and the page wait for the session, each behind its own
 * skeleton (Cache Components: request data stays inside Suspense); the
 * sidebar shows every member's links until the session adds the ones the
 * member's role opens.
 */
export function AppShell({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-screen">
      <aside className="hidden w-60 shrink-0 flex-col bg-sidebar text-sidebar-foreground md:flex">
        <div className="flex h-14 items-center border-b border-sidebar-border px-5">
          <span className="text-sm font-semibold uppercase tracking-widest text-sidebar-primary-foreground">
            IntentGuard
          </span>
        </div>
        {/* usePathname() suspends while a route with dynamic params prerenders */}
        <Suspense fallback={<SidebarNavSkeleton />}>
          <Suspense fallback={<SidebarNav />}>
            <MemberSidebarNav />
          </Suspense>
        </Suspense>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between gap-4 border-b bg-background px-4">
          <Suspense fallback={<AccountSkeleton />}>
            <Account />
          </Suspense>
        </header>
        <main className="flex-1 px-4 py-8 md:px-8">
          <Suspense fallback={<PageSkeleton />}>
            <RequireMembership>{children}</RequireMembership>
          </Suspense>
        </main>
      </div>
    </div>
  );
}

/**
 * The sidebar for the signed-in member's role: the datasets for annotators
 * and researchers (ADR-0029), the experiments for research managers
 * (ADR-0028). Redirects belong to the page guard.
 */
export async function MemberSidebarNav() {
  const me = await getSession();
  const role = me ? activeMembership(me)?.role : null;
  return (
    <SidebarNav
      showDatasets={
        can(role, "datasets.annotate") || can(role, "research.manage")
      }
      showExperiments={can(role, "research.manage")}
    />
  );
}

/** The active organization and the signed-in user; redirects belong to the page guard. */
async function Account() {
  const me = await getSession();
  const active = me ? activeMembership(me) : null;
  if (!me || !active) {
    return null;
  }
  return (
    <>
      <OrgSwitcher memberships={me.memberships} activeId={active.id} />
      <div className="flex items-center gap-3 text-sm">
        <span
          className="hidden text-muted-foreground sm:inline"
          data-testid="user-email"
        >
          {me.user.email}
        </span>
        <LogoutButton />
      </div>
    </>
  );
}

/**
 * Pages render only for a signed-in member of an organization. They are keyed
 * by the active membership: `router.refresh()` after an org switch keeps
 * client state, and a new key starts the page over, so no filter or typed
 * value chosen in one organization carries into another.
 */
export async function RequireMembership({ children }: { children: ReactNode }) {
  const me = await requireSession();
  const active = activeMembership(me);
  if (!active) {
    redirect("/orgs/new");
  }
  return <Fragment key={active.id}>{children}</Fragment>;
}
