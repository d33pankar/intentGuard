import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { filenameFrom, saveBlob } from "./download";

const FILENAME = "intentguard-customer-status-lab-20261101T100000Z.csv";
const OBJECT_URL = "blob:http://localhost/0193b0c4-export";

/** A response whose only header of note is its Content-Disposition. */
function answered(disposition: string | null): Response {
  return new Response(
    "mid\n",
    disposition === null
      ? {}
      : { headers: { "Content-Disposition": disposition } },
  );
}

describe("filenameFrom", () => {
  it.each([
    [`attachment; filename="${FILENAME}"`, FILENAME],
    [`attachment; filename=${FILENAME}`, FILENAME],
    [`attachment;filename = "${FILENAME}" ; size=12`, FILENAME],
    ['attachment; filename="say \\"hi\\".csv"', 'say "hi".csv'],
  ])("reads the name from %s", (disposition, name) => {
    expect(filenameFrom(answered(disposition), "fallback.csv")).toBe(name);
  });

  it("prefers the encoded name (RFC 6266) to the plain one", () => {
    const disposition = `attachment; filename="status.csv"; filename*=UTF-8''Statut%20%C3%A9t%C3%A9.csv`;
    expect(filenameFrom(answered(disposition), "fallback.csv")).toBe(
      "Statut été.csv",
    );
  });

  it("falls back to the plain name when the encoded one cannot be decoded", () => {
    const disposition = `attachment; filename="status.csv"; filename*=UTF-8''bad%E0%A4.csv`;
    expect(filenameFrom(answered(disposition), "fallback.csv")).toBe(
      "status.csv",
    );
  });

  it("keeps only the last segment of a name with a path", () => {
    expect(
      filenameFrom(
        answered('attachment; filename="../../etc/passwd"'),
        "fallback.csv",
      ),
    ).toBe("passwd");
    expect(
      filenameFrom(
        answered('attachment; filename="..\\\\exports\\\\status.csv"'),
        "fallback.csv",
      ),
    ).toBe("status.csv");
  });

  it.each([
    ["no response", undefined],
    ["no header", answered(null)],
    ["a header without a name", answered("attachment")],
    ["an empty name", answered('attachment; filename=""')],
    ["a name that is only a path", answered('attachment; filename="../"')],
    ["a name of dots", answered('attachment; filename=".."')],
  ])("falls back with %s", (_case, response) => {
    expect(filenameFrom(response, "intentguard-decisions.csv")).toBe(
      "intentguard-decisions.csv",
    );
  });
});

describe("saveBlob", () => {
  const createObjectURL = vi.fn((_blob: Blob) => OBJECT_URL);
  const revokeObjectURL = vi.fn((_url: string) => undefined);
  /** Each link clicked: where it led, the name it saves under, whether it was in the page. */
  let clicks: { href: string; download: string; attached: boolean }[];

  beforeEach(() => {
    vi.useFakeTimers();
    // jsdom has no object URLs.
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    createObjectURL.mockClear();
    revokeObjectURL.mockClear();
    clicks = [];
    // jsdom cannot navigate: record the click instead.
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicks.push({
        href: this.href,
        download: this.download,
        attached: this.isConnected,
      });
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("downloads the blob under its name through a temporary link", () => {
    const blob = new Blob(["mid\nMID-000007\n"], { type: "text/csv" });

    saveBlob(blob, FILENAME);

    expect(createObjectURL).toHaveBeenCalledWith(blob);
    expect(clicks).toEqual([
      { href: OBJECT_URL, download: FILENAME, attached: true },
    ]);
    // The link leaves the page once clicked.
    expect(document.querySelector("a")).toBeNull();
  });

  it("releases the object URL after the click, not before the browser has read it", () => {
    saveBlob(new Blob(["{}\n"], { type: "application/jsonl" }), "x.jsonl");
    expect(revokeObjectURL).not.toHaveBeenCalled();

    vi.runAllTimers();

    expect(revokeObjectURL).toHaveBeenCalledOnce();
    expect(revokeObjectURL).toHaveBeenCalledWith(OBJECT_URL);
  });
});
