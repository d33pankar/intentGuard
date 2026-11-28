"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { campaignsListOptions } from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useId, useLayoutEffect, useState } from "react";
import { useForm } from "react-hook-form";
import {
  TASK_DEFAULTS,
  type TaskForm,
  type TaskParsed,
  type TaskValues,
  taskSchema,
} from "@/components/datasets/new-task-form";
import { TaskSelectionFields } from "@/components/datasets/task-selection-fields";
import { useCreateTask } from "@/components/datasets/use-create-task";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { taskHref } from "@/lib/datasets/routes";
import { CASE_LABEL_RULE } from "@/lib/datasets/vocabulary";

/** What each kind of task holds, as the Items select offers it. */
const KIND_OPTIONS = [
  { value: "communication", label: "Communications, drawn by a selection" },
  { value: "case", label: "Cases, added one at a time" },
] as const;

/**
 * Whether the task's items are communications or cases (slice 4.9). A case
 * is one customer and campaign in one window, read across its texts; a case
 * task starts empty and takes cases from a windowed decision's page.
 */
function KindField({ form }: { form: TaskForm }) {
  const id = useId();
  const kind = form.watch("kind");
  return (
    <Field>
      <FieldLabel htmlFor={id}>Items</FieldLabel>
      <NativeSelect id={id} className="w-full" {...form.register("kind")}>
        {KIND_OPTIONS.map((option) => (
          <NativeSelectOption key={option.value} value={option.value}>
            {option.label}
          </NativeSelectOption>
        ))}
      </NativeSelect>
      <FieldDescription data-testid="new-task-kind-note">
        {kind === "case"
          ? `Each item is one customer in one campaign over one window, read across its communications in time order, and gets one label under the case rule (${CASE_LABEL_RULE}). The task starts empty: add cases from a windowed decision, or on the task's page.`
          : "Each item is one communication, labelled on its own."}
      </FieldDescription>
    </Field>
  );
}

/** The task's name and the instructions annotators read above each item. */
function NameFields({ form }: { form: TaskForm }) {
  const ids = { name: useId(), instructions: useId() };
  const { errors } = form.formState;
  return (
    <>
      <Field data-invalid={errors.name ? true : undefined}>
        <FieldLabel htmlFor={ids.name}>Name</FieldLabel>
        <Input
          id={ids.name}
          autoComplete="off"
          {...form.register("name")}
          aria-invalid={errors.name ? true : undefined}
        />
        {errors.name ? <FieldError>{errors.name.message}</FieldError> : null}
      </Field>
      <Field data-invalid={errors.instructions ? true : undefined}>
        <FieldLabel htmlFor={ids.instructions}>
          Instructions (optional)
        </FieldLabel>
        <Textarea
          id={ids.instructions}
          rows={3}
          {...form.register("instructions")}
          aria-invalid={errors.instructions ? true : undefined}
        />
        <FieldDescription>
          Shown to annotators above each item.
        </FieldDescription>
        {errors.instructions ? (
          <FieldError>{errors.instructions.message}</FieldError>
        ) : null}
      </Field>
    </>
  );
}

/**
 * Start an annotation task (ADR-0029, `research.manage`): a name, the
 * instructions annotators read, its kind, and for communications the
 * selection that draws its items (`TaskSelectionFields`); a case task
 * (slice 4.9) starts empty. The API answers 422 `task_empty` when nothing
 * matches; a new task closes the dialog and opens on its page. Next keeps a
 * page it left hidden, state and all: an open dialog does not come back
 * with it.
 */
export function NewTaskDialog() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  useLayoutEffect(() => () => setOpen(false), []);
  const form = useForm<TaskValues, unknown, TaskParsed>({
    resolver: zodResolver(taskSchema),
    defaultValues: TASK_DEFAULTS,
  });
  const kind = form.watch("kind") ?? "communication";
  const campaigns = useQuery({
    ...campaignsListOptions({ query: {} }),
    enabled: open && kind === "communication",
  });
  const task = useCreateTask({
    form,
    onCreated: (id) => {
      setOpen(false);
      router.push(taskHref(id));
    },
  });

  const onOpenChange = (next: boolean) => {
    if (!next && task.pending) {
      return;
    }
    if (next) {
      form.reset(TASK_DEFAULTS);
      task.reset();
    }
    setOpen(next);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger render={<Button />}>New task</DialogTrigger>
      <DialogContent
        className="max-h-[90vh] overflow-y-auto sm:max-w-lg"
        data-testid="new-task-dialog"
      >
        <DialogHeader>
          <DialogTitle>New annotation task</DialogTitle>
          <DialogDescription>
            Two people read each item, blind to each other and to the model.
            {kind === "case"
              ? " The items are cases you add one at a time."
              : " The items are a seeded sample of the communications that match."}
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={form.handleSubmit(task.submit)}
          noValidate
          className="grid gap-4"
        >
          <NameFields form={form} />
          <KindField form={form} />
          {kind === "communication" ? (
            <TaskSelectionFields
              form={form}
              campaigns={campaigns.data?.data ?? []}
            />
          ) : null}
          <output
            className="min-h-4 text-sm text-destructive"
            data-testid="new-task-notice"
          >
            {task.notice}
          </output>
          <DialogFooter>
            <DialogClose
              render={
                <Button
                  type="button"
                  variant="outline"
                  disabled={task.pending}
                />
              }
            >
              Cancel
            </DialogClose>
            <Button type="submit" disabled={task.pending}>
              {task.pending ? "Creating…" : "Create task"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
