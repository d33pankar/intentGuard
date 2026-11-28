import type { ReactNode } from "react";
import { buttonVariants } from "@/components/ui/button";
import {
  BATCH_COLUMNS,
  BATCH_MAX_MIB,
  BATCH_MAX_RECORDS,
  BATCH_TEMPLATE_FILENAME,
  BATCH_TEMPLATE_HREF,
} from "@/lib/batches";

function Code({ children }: { children: ReactNode }) {
  return (
    <code className="rounded-sm bg-muted px-1 py-0.5 font-mono text-[0.85em] text-foreground">
      {children}
    </code>
  );
}

/**
 * Communication import format v1 as the upload page explains it (ADR-0025):
 * the columns of a CSV or JSONL file, a zip of transcripts read from their
 * header blocks, and what the defaults and the keys do. The API's reader
 * (`domain/batch_files.py`) is the authority; the template is built from
 * `BATCH_COLUMNS`, its mirror.
 */
export function BatchFormat() {
  return (
    <div className="space-y-3 text-sm" data-testid="batch-format">
      <p>
        A <Code>.csv</Code> file whose header names any of these columns,{" "}
        <Code>text</Code> among them, or a <Code>.jsonl</Code> file of one
        object per line with the same names:
      </p>
      <p className="break-all">
        <Code>{BATCH_COLUMNS.join(",")}</Code>
      </p>
      <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
        <li>
          Each record is one communication, checked and stored as a single
          upload is: its customer by <Code>mid</Code>, or by <Code>phone</Code>{" "}
          and/or <Code>email</Code> (a new customer takes <Code>full_name</Code>{" "}
          and <Code>address</Code>), and its campaign by{" "}
          <Code>product_code</Code>, <Code>product_id</Code> or{" "}
          <Code>campaign_id</Code>.
        </li>
        <li>
          <Code>event_time</Code> is an RFC 3339 time, or{" "}
          <Code>date_of_call</Code> a date such as <Code>2026-11-21</Code>.
          Without either, the communication is dated when it is ingested. A
          JSONL object may add a <Code>metadata</Code> object.
        </li>
        <li>
          A record sent again with the same <Code>interaction_ref</Code> or{" "}
          <Code>idempotency_key</Code>, or the same transcript for the same
          customer and campaign, is a duplicate: nothing new is stored.
        </li>
        <li>
          A <Code>.zip</Code> holds <Code>.txt</Code> transcripts and{" "}
          <Code>.eml</Code> emails, one per communication. A transcript is read
          from its header block (<Code>Customer Name:</Code>,{" "}
          <Code>Phone:</Code>, <Code>Email:</Code>, <Code>Date of Call:</Code>,{" "}
          <Code>Product ID:</Code>), as the score page reads one; an email is
          the customer&apos;s reply, from its sender and dated by its{" "}
          <Code>Date</Code>, its attachments counted and never read. Folders and{" "}
          <Code>__MACOSX</Code> are skipped; any other member is rejected.
        </li>
        <li>
          UTF-8, up to {BATCH_MAX_RECORDS.toLocaleString("en")} records and{" "}
          {BATCH_MAX_MIB} MiB. A record that cannot be read is rejected with its
          line or member, and the others go ahead.
        </li>
      </ul>
      <a
        className={buttonVariants({ variant: "outline", size: "sm" })}
        href={BATCH_TEMPLATE_HREF}
        download={BATCH_TEMPLATE_FILENAME}
      >
        Download CSV template
      </a>
    </div>
  );
}
