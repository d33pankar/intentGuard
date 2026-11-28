import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

/*
 * Stand-ins for the parts of the app shell that wait on the request: the
 * account in the header, the page and, on routes whose path is only known at
 * request time, the sidebar links. They keep the real sizes so nothing moves
 * when the content streams in.
 */

/** One entry per sidebar link, top to bottom; the widths double as keys. */
const NAV_LABEL_WIDTHS = [
  "w-20",
  "w-24",
  "w-28",
  "w-15",
  "w-18",
  "w-22",
  "w-16",
  "w-14",
  "w-26",
];

export function SidebarNavSkeleton() {
  return (
    <div className="flex flex-col gap-1 p-3" aria-hidden="true">
      {NAV_LABEL_WIDTHS.map((width) => (
        <div key={width} className="flex h-9 items-center gap-2 px-3">
          <Skeleton className="size-4 bg-sidebar-foreground/15" />
          <Skeleton className={cn("h-3.5 bg-sidebar-foreground/15", width)} />
        </div>
      ))}
    </div>
  );
}

/** The organization switcher on the left, the user and sign-out on the right. */
export function AccountSkeleton() {
  return (
    <>
      <Skeleton className="h-4 w-36" aria-hidden="true" />
      <div className="flex items-center gap-3" aria-hidden="true">
        <Skeleton className="hidden h-4 w-44 sm:block" />
        <Skeleton className="h-7 w-20" />
      </div>
    </>
  );
}

/** A page heading followed by its content cards. */
export function PageSkeleton() {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <p className="sr-only">Loading…</p>
      <div className="space-y-2" aria-hidden="true">
        <Skeleton className="h-8 w-56" />
        <Skeleton className="h-4 w-96 max-w-full" />
      </div>
      <Skeleton className="h-36 w-full rounded-xl" aria-hidden="true" />
      <Skeleton className="h-72 w-full rounded-xl" aria-hidden="true" />
    </div>
  );
}
