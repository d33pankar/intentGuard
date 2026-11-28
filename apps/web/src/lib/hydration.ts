import { useSyncExternalStore } from "react";

function subscribeToNothing(): () => void {
  return () => {};
}

/**
 * Whether this render runs in the browser after hydration: false on the
 * server and in the render that hydrates the server's HTML, true from then
 * on (and in any component mounted later). Text that depends on the
 * reader's clock, locale or time zone renders behind it, so the server's
 * HTML and the hydrating render agree: React refuses a mismatch.
 */
export function useHydrated(): boolean {
  return useSyncExternalStore(
    subscribeToNothing,
    () => true,
    () => false,
  );
}
