"use client";

import {
  type AssignIn,
  type AssignmentOut,
  reviewsAssignMutation,
  reviewsUnassignMutation,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";

/** The queue item to assign: a decision in review, or an identity conflict (ADR-0022). */
type Subject =
  | { decisionId: string; conflictId?: undefined }
  | { conflictId: string; decisionId?: undefined };

type AssignmentControlsProps = Subject & {
  assignment: AssignmentOut | null;
  /** The signed-in member's membership, to tell their own assignments apart. */
  membershipId: string | null;
  canDecide: boolean;
};

/**
 * What `reviews_assign` is asked to take for the caller: a decision, the
 * API's default subject, or a conflict. No assignee is named: the API
 * assigns the caller.
 */
function assignBody(subject: Subject): AssignIn {
  return subject.conflictId === undefined
    ? { decision_id: subject.decisionId }
    : { subject_kind: "conflict", conflict_id: subject.conflictId };
}

/**
 * Who works on a queue item, and the buttons to take it or let it go.
 * Assignment only coordinates work: any member who may decide can decide any
 * item, take one assigned to someone else, or unassign it.
 */
export function AssignmentControls(props: AssignmentControlsProps) {
  const { assignment, membershipId, canDecide } = props;
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const settle = {
    onSuccess: () => {
      setNotice(null);
      // The queue rows, this item's lookup and the counts all show the assignee.
      invalidateAfter(queryClient, "assignmentChanged");
    },
    onError: (error: unknown) => setNotice(problemMessage(error)),
  };
  const assign = useMutation({ ...reviewsAssignMutation(), ...settle });
  const unassign = useMutation({ ...reviewsUnassignMutation(), ...settle });
  const mine = assignment !== null && assignment.assignee_id === membershipId;
  const busy = assign.isPending || unassign.isPending;

  let holder = "Unassigned";
  if (mine) {
    holder = "Assigned to you";
  } else if (assignment) {
    holder = `Assigned to ${assignment.assignee_display}`;
  }

  return (
    <div
      className="flex flex-wrap items-center gap-2"
      data-testid="review-assignment"
    >
      <span>{holder}</span>
      {canDecide && !mine ? (
        <Button
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() => assign.mutate({ body: assignBody(props) })}
        >
          Assign to me
        </Button>
      ) : null}
      {canDecide && assignment ? (
        <Button
          size="sm"
          variant="ghost"
          disabled={busy}
          onClick={() =>
            unassign.mutate({ path: { assignment_id: assignment.id } })
          }
        >
          Unassign
        </Button>
      ) : null}
      <output className="text-xs text-destructive">{notice}</output>
    </div>
  );
}
