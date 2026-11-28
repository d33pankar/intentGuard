"use client";

import {
  invitationsCreateMutation,
  invitationsListOptions,
  invitationsRevokeMutation,
  membersListOptions,
  membersRemoveMutation,
  membersSetRoleMutation,
} from "@intentguard/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useId, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { can } from "@/lib/permissions";

export const ROLES = [
  "owner",
  "admin",
  "analyst",
  "reviewer",
  "researcher",
] as const;

export function MembersPanel({
  canManage,
  viewerMembershipId,
}: {
  canManage: boolean;
  /** The signed-in user's membership: changing it changes the page itself. */
  viewerMembershipId: string | null;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  // Set once the viewer removes themselves: the cleared cache must not be
  // refilled from whichever organization the session falls back to.
  const [left, setLeft] = useState(false);
  // Set once the viewer gives themselves a role without members.manage. The
  // page's flag says otherwise until the refresh renders it again; meanwhile
  // listing invitations, like every control here, could only be refused.
  const [demoted, setDemoted] = useState(false);
  const manages = canManage && !demoted;
  const members = useQuery({ ...membersListOptions(), enabled: !left });
  const invitations = useQuery({
    ...invitationsListOptions(),
    enabled: manages && !left,
  });
  const [notice, setNotice] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<(typeof ROLES)[number]>("analyst");
  const emailId = useId();
  const roleId = useId();

  const refreshMembers = () =>
    queryClient.invalidateQueries({ queryKey: membersListOptions().queryKey });
  const refresh = () => {
    refreshMembers();
    queryClient.invalidateQueries({
      queryKey: invitationsListOptions().queryKey,
    });
  };
  const invitationChanged = () => {
    refresh();
    invalidateAfter(queryClient, "invitationChanged");
  };
  const onError = (error: unknown) => setNotice(problemMessage(error));
  const isViewer = (membershipId: string) =>
    membershipId === viewerMembershipId;
  const invite = useMutation({
    ...invitationsCreateMutation(),
    onSuccess: () => {
      setEmail("");
      setNotice("Invitation sent.");
      invitationChanged();
    },
    onError,
  });
  const setRoleMutation = useMutation({
    ...membersSetRoleMutation(),
    onSuccess: (data, variables) => {
      invalidateAfter(queryClient, "memberChanged");
      if (!isViewer(variables.path.membership_id)) {
        refresh();
        return;
      }
      if (can(data.data?.role ?? variables.body.role, "members.manage")) {
        refresh();
      } else {
        setDemoted(true);
        refreshMembers();
      }
      // The server rendered this page's permission flags for the old role.
      router.refresh();
    },
    onError,
  });
  const remove = useMutation({
    ...membersRemoveMutation(),
    onSuccess: (_data, variables) => {
      if (!isViewer(variables.path.membership_id)) {
        refresh();
        invalidateAfter(queryClient, "memberChanged");
        return;
      }
      // No longer a member. Query keys carry no organization, so drop all of
      // its data before the next page; the server picks another organization
      // or none, and the refresh renders the whole frame for it.
      setLeft(true);
      queryClient.clear();
      router.push("/dashboard");
      router.refresh();
    },
    onError,
  });
  const revoke = useMutation({
    ...invitationsRevokeMutation(),
    onSuccess: invitationChanged,
    onError,
  });

  if (left) {
    return (
      <output className="block text-sm text-muted-foreground">
        You are no longer a member of this organization.
      </output>
    );
  }

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Members</CardTitle>
          <CardDescription>
            People with access to this organization.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {members.isPending ? (
            <p className="text-sm text-muted-foreground">Loading…</p>
          ) : null}
          {members.isError ? (
            <p className="text-sm text-destructive">
              {problemMessage(members.error)}
            </p>
          ) : null}
          <ul className="divide-y" data-testid="members-list">
            {(members.data?.data ?? []).map((m) => (
              <li
                key={m.id}
                className="flex items-center justify-between gap-4 py-3 text-sm"
              >
                <div className="min-w-0">
                  <p className="truncate font-medium">{m.user.email}</p>
                  <p className="truncate text-xs text-muted-foreground">
                    {m.user.display_name || "—"}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  {manages ? (
                    <select
                      aria-label={`Role for ${m.user.email}`}
                      className="h-8 rounded-md border border-input bg-background px-2 text-sm"
                      value={m.role}
                      onChange={(e) =>
                        setRoleMutation.mutate({
                          path: { membership_id: m.id },
                          body: { role: e.target.value },
                        })
                      }
                    >
                      {ROLES.map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <Badge variant="secondary">{m.role}</Badge>
                  )}
                  {manages ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        if (
                          window.confirm(
                            `Remove ${m.user.email} from the organization?`,
                          )
                        ) {
                          remove.mutate({ path: { membership_id: m.id } });
                        }
                      }}
                    >
                      Remove
                    </Button>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>

      {manages ? (
        <Card>
          <CardHeader>
            <CardTitle>Invite</CardTitle>
            <CardDescription>
              They receive an email with a link that expires in 7 days.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <form
              className="flex flex-col gap-3 sm:flex-row sm:items-end"
              onSubmit={(e) => {
                e.preventDefault();
                invite.mutate({ body: { email, role } });
              }}
            >
              <Field className="sm:flex-1">
                <FieldLabel htmlFor={emailId}>Email</FieldLabel>
                <Input
                  id={emailId}
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </Field>
              <Field className="sm:w-40">
                <FieldLabel htmlFor={roleId}>Role</FieldLabel>
                <NativeSelect
                  id={roleId}
                  value={role}
                  onChange={(e) =>
                    setRole(e.target.value as (typeof ROLES)[number])
                  }
                >
                  {ROLES.map((r) => (
                    <NativeSelectOption key={r} value={r}>
                      {r}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </Field>
              <Button type="submit" disabled={invite.isPending}>
                Send invitation
              </Button>
            </form>
            <output
              className="block min-h-4 text-xs text-muted-foreground"
              data-testid="members-notice"
            >
              {notice}
            </output>
            <ul className="divide-y" data-testid="invitations-list">
              {(invitations.data?.data ?? []).map((i) => (
                <li
                  key={i.id}
                  className="flex items-center justify-between gap-4 py-2 text-sm"
                >
                  <span>
                    {i.email} <Badge variant="secondary">{i.role}</Badge>
                  </span>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() =>
                      revoke.mutate({ path: { invitation_id: i.id } })
                    }
                  >
                    Revoke
                  </Button>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
