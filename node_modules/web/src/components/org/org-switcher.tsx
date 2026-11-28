"use client";

import {
  type MembershipOut,
  meSetActiveOrgMutation,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useId } from "react";
import { problemMessage } from "@/lib/api/errors";

export function OrgSwitcher({
  memberships,
  activeId,
}: {
  memberships: MembershipOut[];
  activeId: string;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const id = useId();
  const switchOrg = useMutation({
    ...meSetActiveOrgMutation(),
    onSuccess: () => {
      // Query keys carry no organization: drop the old one's data before the
      // refreshed page renders, so none of it shows under the new one.
      queryClient.clear();
      router.refresh();
    },
  });
  if (memberships.length <= 1) {
    const only = memberships[0];
    return (
      <span className="truncate text-sm font-medium" data-testid="active-org">
        {only?.org.name}
      </span>
    );
  }
  return (
    <div className="flex items-center gap-2">
      <label htmlFor={id} className="flex items-center gap-2 text-sm">
        <span className="sr-only">Organization</span>
        <select
          id={id}
          data-testid="active-org"
          className="h-8 rounded-md border border-input bg-background px-2 text-sm"
          value={memberships.find((m) => m.id === activeId)?.org.id}
          disabled={switchOrg.isPending}
          onChange={(e) =>
            switchOrg.mutate({ body: { org_id: e.target.value } })
          }
        >
          {memberships.map((m) => (
            <option key={m.id} value={m.org.id}>
              {m.org.name}
            </option>
          ))}
        </select>
      </label>
      {switchOrg.isError ? (
        <span role="alert" className="text-xs text-destructive">
          {problemMessage(switchOrg.error, "Could not switch organization")}
        </span>
      ) : null}
    </div>
  );
}
