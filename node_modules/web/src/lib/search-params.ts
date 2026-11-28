/*
 * A page's view written back to its address, so a reload shows what was
 * shown: the tab, the chosen campaign. Next integrates the browser's own
 * `history.replaceState` with its router, so nothing is fetched again.
 */

/**
 * Sets each of `updates` in the address's query (a null or empty value
 * removes it), replacing the history entry; nothing happens when the
 * address already reads so, or outside a browser.
 */
export function replaceSearchParams(
  updates: Readonly<Record<string, string | null>>,
): void {
  if (typeof window === "undefined") {
    return;
  }
  const url = new URL(window.location.href);
  for (const [key, value] of Object.entries(updates)) {
    if (value) {
      url.searchParams.set(key, value);
    } else {
      url.searchParams.delete(key);
    }
  }
  if (url.href !== window.location.href) {
    window.history.replaceState(null, "", url);
  }
}
