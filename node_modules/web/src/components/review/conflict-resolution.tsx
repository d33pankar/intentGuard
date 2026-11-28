"use client";

import type {
  ConflictCandidateOut,
  ConflictOut,
} from "@intentguard/api-client";
import { useState } from "react";
import { MidLink } from "@/components/customers/mid-link";
import { MergeDialog } from "@/components/review/merge-dialog";
import { formatDate } from "@/lib/format";
import {
  conflictVerdictLabel,
  type MergeStanding,
  mergeStanding,
} from "@/lib/reviews";

/**
 * A resolved conflict: its verdict, when it was resolved and the reviewer's
 * note; for the same customer, the survivor and, for each other candidate,
 * where the merge stands. Members who may merge (`customers.merge`) merge a
 * candidate still apart from the survivor here.
 */
export function ConflictResolution({
  conflict,
  canMerge,
}: {
  conflict: ConflictOut;
  canMerge: boolean;
}) {
  const survivor =
    conflict.candidates.find((c) => c.mid === conflict.survivor_mid) ?? null;
  const others = survivor
    ? conflict.candidates.filter((c) => c.mid !== survivor.mid)
    : [];
  return (
    <div className="space-y-4 text-sm" data-testid="conflict-resolution">
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2">
        <dt className="text-muted-foreground">Verdict</dt>
        <dd className="font-medium" data-testid="conflict-verdict">
          {conflictVerdictLabel(conflict.verdict)}
        </dd>
        {survivor ? (
          <>
            <dt className="text-muted-foreground">Survivor</dt>
            <dd data-testid="conflict-survivor">
              <MidLink mid={survivor.mid} />
            </dd>
          </>
        ) : null}
        <dt className="text-muted-foreground">Resolved</dt>
        <dd>
          {conflict.resolved_at ? (
            <time dateTime={conflict.resolved_at}>
              {formatDate(conflict.resolved_at)}
            </time>
          ) : (
            "—"
          )}
        </dd>
        {conflict.resolution ? (
          <>
            <dt className="text-muted-foreground">Note</dt>
            <dd
              className="whitespace-pre-wrap"
              data-testid="conflict-resolution-note"
            >
              {conflict.resolution}
            </dd>
          </>
        ) : null}
      </dl>
      {survivor
        ? others.map((other) => (
            <MergeLine
              key={other.id}
              conflictId={conflict.id}
              survivor={survivor}
              other={other}
              canMerge={canMerge}
            />
          ))
        : null}
    </div>
  );
}

/**
 * Where one other candidate stands against the survivor: merged into it,
 * merged elsewhere, held back because the survivor was merged since, or
 * still to merge, by a member who may merge.
 */
function MergeLine({
  conflictId,
  survivor,
  other,
  canMerge,
}: {
  conflictId: string;
  survivor: ConflictCandidateOut;
  other: ConflictCandidateOut;
  canMerge: boolean;
}) {
  // Shown at once; the conflict, read again, then says so too.
  const [merged, setMerged] = useState(false);
  const standing: MergeStanding = merged
    ? { state: "merged" }
    : mergeStanding(other, survivor);

  switch (standing.state) {
    case "merged":
      return (
        <p className="font-medium" data-testid="merge-done">
          Merged: <MidLink mid={other.mid} /> now shows under{" "}
          <MidLink mid={survivor.mid} />.
        </p>
      );
    case "elsewhere":
      return (
        <p data-testid="merge-elsewhere">
          <MidLink mid={other.mid} /> was merged into{" "}
          <MidLink mid={standing.into} /> instead.
        </p>
      );
    case "blocked":
      return (
        <p data-testid="merge-blocked">
          <MidLink mid={survivor.mid} /> was itself merged into{" "}
          <MidLink mid={standing.into} /> since, so <MidLink mid={other.mid} />{" "}
          cannot be merged into it.
        </p>
      );
    default:
      return canMerge ? (
        <MergeDialog
          conflictId={conflictId}
          survivorMid={survivor.mid}
          mergedMid={other.mid}
          onMerged={() => setMerged(true)}
        />
      ) : (
        <p className="text-muted-foreground" data-testid="merge-pending">
          Owners and admins merge {other.mid} into {survivor.mid}.
        </p>
      );
  }
}
