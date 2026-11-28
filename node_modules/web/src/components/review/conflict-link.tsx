import Link from "next/link";
import type { Notice } from "@/lib/api/errors";
import { conflictHref } from "@/lib/reviews";
import { cn } from "@/lib/utils";

/** An identity conflict named by its id, which opens its page (ADR-0022). */
export function ConflictLink({
  conflictId,
  className,
}: {
  conflictId: string;
  className?: string;
}) {
  return (
    <Link
      className={cn("underline underline-offset-2", className)}
      href={conflictHref(conflictId)}
    >
      identity conflict <span className="font-mono text-xs">{conflictId}</span>
    </Link>
  );
}

/**
 * A form's notice: its message and, for a submission refused as an identity
 * conflict, a link to the conflict it was recorded as, where a reviewer
 * decides it. `problemNotice` is the same notice as plain text.
 */
export function NoticeText({ notice }: { notice: Notice | null }) {
  if (!notice) {
    return null;
  }
  if (!notice.conflictId) {
    return notice.message;
  }
  return (
    <>
      {notice.message} (<ConflictLink conflictId={notice.conflictId} />)
    </>
  );
}
