"use client";

import { type RefObject, useEffect, useRef } from "react";

/**
 * A ref whose element takes focus when it mounts, if `enabled`. After a
 * reading is saved or a dispute settled, what the keyboard was on goes away
 * (the next item's form, or the outcome, replaces it), and focus would
 * otherwise fall back to the page.
 */
export function useFocusOnMount<T extends HTMLElement>(
  enabled: boolean,
): RefObject<T | null> {
  const ref = useRef<T>(null);
  useEffect(() => {
    if (enabled) {
      ref.current?.focus();
    }
  }, [enabled]);
  return ref;
}
