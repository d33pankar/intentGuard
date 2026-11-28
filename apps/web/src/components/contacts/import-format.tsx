import type { ReactNode } from "react";
import { buttonVariants } from "@/components/ui/button";
import {
  CONTACT_CHANNELS,
  CONTACT_OUTCOMES,
  IMPORT_COLUMNS,
  IMPORT_MAX_MIB,
  IMPORT_MAX_ROWS,
  IMPORT_TEMPLATE_PATH,
} from "@/lib/contacts";

function Code({ children }: { children: ReactNode }) {
  return (
    <code className="rounded-sm bg-muted px-1 py-0.5 font-mono text-[0.85em] text-foreground">
      {children}
    </code>
  );
}

/** Values as a sentence reads them: "a, b or c". */
function oneOf(values: readonly string[]): string {
  return `${values.slice(0, -1).join(", ")} or ${values.at(-1)}`;
}

/**
 * Import format v1 as the import page explains it: the columns, the two
 * vocabularies, how a row names its customer and campaign, and what a known
 * event id does. The API's reader (`contacts/services.py`) is the authority;
 * the template under `public/` is a header and one valid row.
 */
export function ImportFormat() {
  return (
    <div className="space-y-3 text-sm" data-testid="import-format">
      <p>
        A <Code>.csv</Code> file whose header names these columns, in this
        order, or a <Code>.jsonl</Code> file of one object per line with the
        same names:
      </p>
      <p className="break-all">
        <Code>{IMPORT_COLUMNS.join(",")}</Code>
      </p>
      <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
        <li>
          <Code>channel</Code> is {oneOf(CONTACT_CHANNELS)}.
        </li>
        <li>
          <Code>outcome</Code> is {oneOf(CONTACT_OUTCOMES)}. Only connected
          counts as contact; every other outcome is a failed attempt.
        </li>
        <li>
          A row names its customer by <Code>mid</Code>, or by <Code>phone</Code>{" "}
          and/or <Code>email</Code> (a new customer takes <Code>full_name</Code>
          ), and its campaign by <Code>product_code</Code> (the product's
          default campaign) or <Code>campaign_id</Code>.
        </li>
        <li>
          <Code>occurred_at</Code> is an RFC 3339 time with a UTC offset, such
          as <Code>2026-10-30T09:00:00+05:30</Code>.{" "}
          <Code>duration_seconds</Code> and <Code>agent_ref</Code> may be empty.
        </li>
        <li>
          <Code>event_id</Code> is your system's id for the attempt. A known
          event id changes nothing: a file imported again reports its rows as
          duplicates.
        </li>
        <li>
          UTF-8, up to {IMPORT_MAX_ROWS.toLocaleString("en")} rows and{" "}
          {IMPORT_MAX_MIB} MiB. A value that starts with <Code>+</Code>,{" "}
          <Code>=</Code>, <Code>-</Code> or <Code>@</Code> may carry a leading{" "}
          <Code>'</Code>, as a spreadsheet writes it and the template does; the
          importer removes it.
        </li>
      </ul>
      <a
        className={buttonVariants({ variant: "outline", size: "sm" })}
        href={IMPORT_TEMPLATE_PATH}
        download
      >
        Download the CSV template
      </a>
    </div>
  );
}
