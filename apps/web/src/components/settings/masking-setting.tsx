"use client";

import { orgsUpdateMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldLabel,
} from "@/components/ui/field";
import { Switch } from "@/components/ui/switch";
import { problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";

const SAVED = {
  on: "Masking is on: phones and emails in new text are stored as [phone] and [email].",
  off: "Masking is off: new text is stored as received.",
} as const;

interface MaskingSettingProps {
  /** Whether the organization masks phones and emails now. */
  maskPii: boolean;
  canManage: boolean;
}

/**
 * Masking (ADR-0024): while it is on, phone numbers and email addresses in
 * new transcripts, review notes and override reasons are stored as `[phone]`
 * and `[email]`. It is forward-only and what it masked cannot be restored,
 * so turning it on asks first; turning it off does not. The switch moves
 * once the API has saved the change.
 */
export function MaskingSetting({ maskPii, canManage }: MaskingSettingProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const switchId = useId();
  const [enabled, setEnabled] = useState(maskPii);
  const [confirming, setConfirming] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [dialogNotice, setDialogNotice] = useState<string | null>(null);
  const update = useMutation({
    ...orgsUpdateMutation(),
    onSuccess: (saved, { body }) => {
      const on = saved.data?.mask_pii ?? body.mask_pii === true;
      setEnabled(on);
      setConfirming(false);
      setNotice(on ? SAVED.on : SAVED.off);
      invalidateAfter(queryClient, "organizationUpdated");
      router.refresh();
    },
    onError: (error, { body }) => {
      // Turning masking on is refused inside the dialog that asked for it.
      if (body.mask_pii) {
        setDialogNotice(problemMessage(error));
      } else {
        setNotice(problemMessage(error));
      }
    },
  });

  const onCheckedChange = (checked: boolean) => {
    setNotice(null);
    if (checked) {
      setDialogNotice(null);
      setConfirming(true);
      return;
    }
    update.mutate({ body: { mask_pii: false } });
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Masking</CardTitle>
        <CardDescription>
          Phone numbers and email addresses in transcripts, review notes and
          override reasons are stored as [phone] and [email] when they are
          received. While masking is on, customer status exports leave names
          out.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-2">
        <Field orientation="horizontal">
          <Switch
            id={switchId}
            checked={enabled}
            onCheckedChange={onCheckedChange}
            disabled={!canManage || update.isPending}
          />
          <FieldContent>
            <FieldLabel htmlFor={switchId}>
              Mask phones and emails in new text
            </FieldLabel>
            <FieldDescription>
              Text stored before masking was turned on keeps its numbers and
              addresses, and masked text cannot be restored.
            </FieldDescription>
          </FieldContent>
        </Field>
        <output className="block min-h-4 text-xs text-muted-foreground">
          {notice}
        </output>
      </CardContent>
      <ConfirmMaskingDialog
        open={confirming}
        onOpenChange={setConfirming}
        onConfirm={() => {
          setDialogNotice(null);
          update.mutate({ body: { mask_pii: true } });
        }}
        pending={update.isPending}
        notice={dialogNotice}
      />
    </Card>
  );
}

interface ConfirmMaskingDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => void;
  pending: boolean;
  /** Why the API refused to turn masking on, if it did. */
  notice: string | null;
}

/** The irreversible change, said before it is made: new text only, and no way back. */
function ConfirmMaskingDialog({
  open,
  onOpenChange,
  onConfirm,
  pending,
  notice,
}: ConfirmMaskingDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="masking-dialog">
        <DialogHeader>
          <DialogTitle>Turn on masking?</DialogTitle>
          <DialogDescription>
            From now on, phone numbers and email addresses in new transcripts,
            review notes and override reasons are stored as [phone] and [email].
          </DialogDescription>
        </DialogHeader>
        <ul className="list-disc space-y-1 pl-5">
          <li>Text already stored is not rewritten.</li>
          <li>
            Masked text cannot be restored, even if masking is turned off later.
          </li>
        </ul>
        <output
          className="min-h-4 text-sm text-destructive"
          data-testid="masking-notice"
        >
          {notice}
        </output>
        <DialogFooter>
          <DialogClose render={<Button type="button" variant="outline" />}>
            Cancel
          </DialogClose>
          <Button type="button" onClick={onConfirm} disabled={pending}>
            {pending ? "Turning on…" : "Turn on masking"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
