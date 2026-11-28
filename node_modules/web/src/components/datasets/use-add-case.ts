"use client";

import {
  type AnnotationItemOut,
  annotationItemsCreateMutation,
  type CaseItemIn,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { invalidateAfter } from "@/lib/api/invalidate";
import { caseRefusal } from "@/lib/datasets/cases";

/**
 * Adding a case to a case task (`annotation_items_create`, slice 4.9): the
 * task's size, its items and the next item to read are stale once it is
 * added. A refusal is said in the screen's words (`caseRefusal`), and one
 * that means the page read the task out of date (closed meanwhile) reads it
 * again.
 */
export function useAddCase({
  onAdded,
}: {
  onAdded?: (item: AnnotationItemOut, taskId: string) => void;
} = {}) {
  const queryClient = useQueryClient();
  const [refusal, setRefusal] = useState<string | null>(null);
  const add = useMutation({
    ...annotationItemsCreateMutation(),
    onSuccess: (data, variables) => {
      void invalidateAfter(queryClient, "annotationItemCreated");
      if (data.data) {
        onAdded?.(data.data, variables.path.task_id);
      }
    },
    onError: (error) => {
      const refused = caseRefusal(error);
      setRefusal(refused.message);
      if (refused.stale) {
        void invalidateAfter(queryClient, refused.stale);
      }
    },
  });
  return {
    submit: (taskId: string, body: CaseItemIn) => {
      setRefusal(null);
      add.mutate({ path: { task_id: taskId }, body });
    },
    pending: add.isPending,
    added: add.data?.data ?? null,
    refusal,
    reset: () => {
      setRefusal(null);
      add.reset();
    },
  };
}
