"use client";

import { annotationTasksCreateMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  TASK_FIELDS,
  type TaskForm,
  type TaskParsed,
  taskBody,
} from "@/components/datasets/new-task-form";
import { fieldMessages, problemCode, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";

const EMPTY_SELECTION =
  "No communication with text matches this selection. Widen it, or let it take communications other tasks hold.";

/**
 * Creating a task (`annotation_tasks_create`): the tasks list is stale once
 * it is created, and `onCreated` goes on to it. A field the API names is
 * marked on the form; an empty selection (422 `task_empty`) and anything
 * else are the `notice`.
 */
export function useCreateTask({
  form,
  onCreated,
}: {
  form: TaskForm;
  onCreated: (taskId: string) => void;
}) {
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const create = useMutation({
    ...annotationTasksCreateMutation(),
    onSuccess: (data) => {
      invalidateAfter(queryClient, "annotationTaskCreated");
      const id = data.data?.id;
      if (id) {
        onCreated(id);
      }
    },
    onError: (error) => {
      if (problemCode(error) === "task_empty") {
        setNotice(EMPTY_SELECTION);
        return;
      }
      const fields = fieldMessages(error);
      const named = TASK_FIELDS.filter((name) => fields[name]);
      for (const name of named) {
        form.setError(name, { message: fields[name] });
      }
      if (named.length === 0) {
        setNotice(problemMessage(error));
      }
    },
  });
  return {
    submit: (values: TaskParsed) => {
      setNotice(null);
      create.mutate({ body: taskBody(values) });
    },
    pending: create.isPending,
    notice,
    reset: () => {
      setNotice(null);
      create.reset();
    },
  };
}
