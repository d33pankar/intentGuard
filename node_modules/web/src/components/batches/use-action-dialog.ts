"use client";

import { type RefObject, useLayoutEffect, useRef, useState } from "react";

/** The state of a confirmation dialog for an action on a batch, and its handlers. */
export interface ActionDialog {
  /** For the button that opens the dialog: focus goes back to it on a plain close. */
  trigger: RefObject<HTMLButtonElement | null>;
  /**
   * For the button that dismisses it, where focus starts (`<DialogContent
   * initialFocus>`): Enter never confirms, nor follows a link, by accident.
   */
  dismiss: RefObject<HTMLButtonElement | null>;
  open: boolean;
  /** Why the action was refused, as the API worded it, or null. */
  notice: string | null;
  setNotice: (notice: string | null) => void;
  /** For `<Dialog onOpenChange>`, and to open it from the button. */
  onOpenChange: (open: boolean) => void;
  /** The action went through: the dialog closes and focus goes to `returnFocus`. */
  succeeded: () => void;
  /** For `<DialogContent finalFocus>`. */
  finalFocus: () => boolean | HTMLElement;
  /** For `<Dialog onOpenChangeComplete>`. */
  onOpenChangeComplete: (open: boolean) => void;
  /**
   * Runs the confirmed action unless an earlier run is still in flight, so
   * two clicks in one tick (before `pending` disables the button) send one
   * request. The action calls `settled` once its request ends.
   */
  once: (act: (settled: () => void) => void) => void;
}

/**
 * What the confirmations on a batch's page (cancel, retry) share:
 *
 * - While the action is under way (`pending`) the dialog cannot be
 *   dismissed: its answer shows there.
 * - Opening it starts afresh, without an earlier answer (`onOpen` resets
 *   the action), and focus starts on the button that dismisses it.
 * - On a plain close focus goes back to the button, or to `returnFocus`
 *   when the button is gone (what the page read meanwhile took it away).
 *   After the action went through, the dialog leaves focus alone and hands
 *   it to `returnFocus` (the page's heading) once it has closed: the button
 *   may go with the change, before or after the dialog closes. The dialog
 *   itself stays mounted whatever the subject's state, so its answer and
 *   that hand-over survive the page reading the subject again.
 * - Activity keeps state when Next hides the page: an open dialog and its
 *   answer do not come back with it.
 * - The confirmation runs once at a time (`once`): a double click sends one
 *   request.
 */
export function useActionDialog({
  pending,
  returnFocus,
  onOpen,
}: {
  pending: boolean;
  returnFocus?: RefObject<HTMLElement | null>;
  onOpen?: () => void;
}): ActionDialog {
  const trigger = useRef<HTMLButtonElement>(null);
  const dismiss = useRef<HTMLButtonElement>(null);
  // Set when the action went through; cleared when the dialog opens again.
  const acted = useRef(false);
  // Set while the confirmed action's request is in flight.
  const inFlight = useRef(false);
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useLayoutEffect(
    () => () => {
      setOpen(false);
      setNotice(null);
    },
    [],
  );

  return {
    trigger,
    dismiss,
    open,
    notice,
    setNotice,
    onOpenChange: (next) => {
      if (!next && pending) {
        return;
      }
      if (next) {
        acted.current = false;
        inFlight.current = false;
        setNotice(null);
        onOpen?.();
      }
      setOpen(next);
    },
    succeeded: () => {
      acted.current = true;
      setOpen(false);
    },
    finalFocus: () => {
      if (acted.current) {
        return false;
      }
      return trigger.current ? true : (returnFocus?.current ?? true);
    },
    onOpenChangeComplete: (isOpen) => {
      if (!isOpen && acted.current) {
        (returnFocus?.current ?? trigger.current)?.focus();
      }
    },
    once: (act) => {
      if (inFlight.current) {
        return;
      }
      inFlight.current = true;
      act(() => {
        inFlight.current = false;
      });
    },
  };
}
