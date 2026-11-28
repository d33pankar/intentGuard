"use client";

import type { ExtractOut } from "@intentguard/api-client";
import { type ReactNode, useId } from "react";
import { ExtractPreview } from "@/components/communications/extract-preview";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";

function Code({ children }: { children: ReactNode }) {
  return (
    <code className="rounded-sm bg-muted px-1 py-0.5 font-mono text-[0.85em] text-foreground">
      {children}
    </code>
  );
}

/** What the text card says and takes on each text channel. */
interface TextChannelCopy {
  title: string;
  description: ReactNode;
  fileLabel: string;
  accept: string;
  fileDescription: string;
  pasteLabel: string;
  placeholder: string;
  reading: string;
}

const COPY: Readonly<Record<"call" | "email", TextChannelCopy>> = {
  call: {
    title: "Call transcript",
    description: (
      <>
        A .txt file or pasted text. A <Code>Key: value</Code> header block is
        read for the fields below, then stripped before scoring; only the
        customer&apos;s turns are scored when the speakers are labelled.
      </>
    ),
    fileLabel: "Transcript file",
    accept: ".txt,text/plain",
    fileDescription: "UTF-8 text, up to 200 KiB.",
    pasteLabel: "Or paste the transcript",
    placeholder: "Agent: Hello, this is …\nCustomer: Yes, send me the details.",
    reading: "Reading the transcript…",
  },
  email: {
    title: "Email reply",
    description: (
      <>
        Only what the customer wrote is a communication: an email we sent them
        is a contact attempt, recorded on Contacts. A .eml file is read for its
        sender, its date and the customer&apos;s reply; quoted lines, the thread
        the reply quotes and a signature after <Code>--</Code> are left out. The
        subject is scored with the reply unless it is a reply&apos;s (
        <Code>Re:</Code>) or a forward&apos;s.
      </>
    ),
    fileLabel: "Message file (.eml)",
    accept: ".eml,message/rfc822",
    fileDescription:
      "Up to 1 MiB. Attachments are counted, never read or stored; the reply is stored, never the file.",
    pasteLabel: "Or paste the customer's reply",
    placeholder:
      "Yes, please send me the details.\n\nOn Mon, 16 Nov 2026 at 10:00, Offers wrote:\n> Would you like to hear about our plan?",
    reading: "Reading the email…",
  },
};

/**
 * The text of a call or an email: a file, previewed by
 * `communications_extract`, or pasted text. The caller holds the file and
 * the text and reads the preview.
 */
export function IngestTextCard({
  channel,
  pasted,
  fileKey,
  reading,
  preview,
  onFileChange,
  onPastedChange,
  onPastedBlur,
}: {
  channel: "call" | "email";
  pasted: string;
  /** Changes when the file is dropped, so the input shows none. */
  fileKey: number;
  /** Whether the preview is being read. */
  reading: boolean;
  preview: ExtractOut | null;
  onFileChange: (file: File | null) => void;
  onPastedChange: (text: string) => void;
  onPastedBlur?: () => void;
}) {
  const ids = { file: useId(), text: useId() };
  const copy = COPY[channel];
  return (
    <Card data-testid={`ingest-${channel}`}>
      <CardHeader>
        <CardTitle>{copy.title}</CardTitle>
        <CardDescription>{copy.description}</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4 md:grid-cols-2">
        <Field>
          <FieldLabel htmlFor={ids.file}>{copy.fileLabel}</FieldLabel>
          <Input
            key={fileKey}
            id={ids.file}
            type="file"
            accept={copy.accept}
            onChange={(e) => onFileChange(e.target.files?.[0] ?? null)}
          />
          <FieldDescription>{copy.fileDescription}</FieldDescription>
        </Field>
        <Field>
          <FieldLabel htmlFor={ids.text}>{copy.pasteLabel}</FieldLabel>
          <Textarea
            id={ids.text}
            rows={6}
            value={pasted}
            placeholder={copy.placeholder}
            onChange={(e) => onPastedChange(e.target.value)}
            onBlur={onPastedBlur}
          />
        </Field>
        {reading ? (
          <p className="text-sm text-muted-foreground md:col-span-2">
            {copy.reading}
          </p>
        ) : null}
        {preview ? <ExtractPreview preview={preview} /> : null}
      </CardContent>
    </Card>
  );
}
