"use client";

import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";

/*
 * The filters both review queues share (decisions and identity conflicts):
 * who an item is assigned to, overdue items only, and a customer search.
 * Each filter narrows the list at once; the search when it is submitted.
 */

/** The API ignores a shorter search (`q`). */
export const MIN_SEARCH_CHARS = 2;

const ASSIGNEES = [
  { value: "any", label: "Anyone" },
  { value: "me", label: "Assigned to me" },
  { value: "unassigned", label: "Unassigned" },
] as const;

export type Assignee = (typeof ASSIGNEES)[number]["value"];

function isAssignee(value: string): value is Assignee {
  return ASSIGNEES.some((a) => a.value === value);
}

/**
 * Whose items the queue lists. Only members who may decide work items, so
 * only they are offered their own.
 */
export function AssigneeFilter({
  value,
  onChange,
  canDecide,
}: {
  value: Assignee;
  onChange: (assignee: Assignee) => void;
  canDecide: boolean;
}) {
  const id = useId();
  const options = canDecide
    ? ASSIGNEES
    : ASSIGNEES.filter((a) => a.value !== "me");
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>Assignee</Label>
      <NativeSelect
        id={id}
        value={value}
        onChange={(e) =>
          onChange(isAssignee(e.target.value) ? e.target.value : "any")
        }
      >
        {options.map((a) => (
          <NativeSelectOption key={a.value} value={a.value}>
            {a.label}
          </NativeSelectOption>
        ))}
      </NativeSelect>
    </div>
  );
}

/** Only the items past the organization's review SLA. */
export function OverdueFilter({
  checked,
  onChange,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  const id = useId();
  return (
    <div className="flex h-8 items-center gap-2">
      <Checkbox
        id={id}
        checked={checked}
        onCheckedChange={(next) => onChange(next)}
      />
      <Label htmlFor={id} className="font-normal">
        Overdue only
      </Label>
    </div>
  );
}

/**
 * A customer search, sent when submitted: trimmed, and only once it is long
 * enough for the API to use it. A shorter term clears the search.
 */
export function SearchFilter({
  placeholder,
  onSearch,
}: {
  placeholder: string;
  onSearch: (q: string) => void;
}) {
  const id = useId();
  const [search, setSearch] = useState("");
  return (
    <form
      className="flex flex-1 items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        const term = search.trim();
        onSearch(term.length >= MIN_SEARCH_CHARS ? term : "");
      }}
    >
      <div className="flex-1 space-y-1.5">
        <Label htmlFor={id}>Find a customer</Label>
        <Input
          id={id}
          type="search"
          placeholder={placeholder}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>
      <Button type="submit" variant="outline">
        Search
      </Button>
    </form>
  );
}
