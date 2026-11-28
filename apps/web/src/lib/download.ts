/**
 * Files the API sends as downloads (ADR-0023). The generated SDK hands over
 * the body as a Blob (`parseAs: "blob"`), and the browser saves it through an
 * object URL under the name the API gave it.
 */

/** `filename*=UTF-8''…` (RFC 6266, RFC 8187): a charset, a language, the percent-encoded name. */
const ENCODED_NAME = /filename\*\s*=\s*([^';\s]*)'[^']*'([^;\s]+)/i;
/** `filename="…"`, with backslash escapes, or a bare `filename=…`. */
const PLAIN_NAME = /filename\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^;\s]+))/i;

function encodedName(disposition: string): string | null {
  const match = ENCODED_NAME.exec(disposition);
  if (!match || match[1].toLowerCase() !== "utf-8") {
    return null;
  }
  try {
    return decodeURIComponent(match[2]);
  } catch {
    return null;
  }
}

function plainName(disposition: string): string | null {
  const match = PLAIN_NAME.exec(disposition);
  if (!match) {
    return null;
  }
  return match[1] === undefined ? match[2] : match[1].replace(/\\(.)/g, "$1");
}

/** The last segment of a name, so it names a file and never a folder; "" when none is left. */
function baseName(name: string): string {
  const last = name.split(/[/\\]/).pop()?.trim() ?? "";
  return /^\.*$/.test(last) ? "" : last;
}

/**
 * The file name a response's `Content-Disposition` gives, the encoded form
 * first, else `fallback` (no response, no header, or no usable name).
 */
export function filenameFrom(
  response: Response | undefined,
  fallback: string,
): string {
  const disposition = response?.headers.get("Content-Disposition") ?? "";
  const name = [encodedName(disposition), plainName(disposition)]
    .map((candidate) => (candidate === null ? "" : baseName(candidate)))
    .find((candidate) => candidate !== "");
  return name ?? fallback;
}

/**
 * Saves `blob` as a download named `filename`: an object URL, a temporary
 * link that downloads it and leaves the page, then the URL is released. It
 * is released on a later task, since a browser may read it after the click
 * has returned.
 */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
