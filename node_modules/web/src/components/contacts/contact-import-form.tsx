"use client";

import {
  type ContactImportOut,
  contactAttemptsImportMutation,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useId, useState } from "react";
import { ImportFormat } from "@/components/contacts/import-format";
import { ImportReport } from "@/components/contacts/import-report";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { fieldMessages, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  IMPORT_FILE_TYPES,
  IMPORT_MAX_MIB,
  IMPORT_MAX_ROWS,
  importFileProblem,
  importSummary,
} from "@/lib/contacts";

/**
 * The import page's form: a file of contact attempts in import format v1,
 * then the API's report on every row. Importing needs
 * `communications.ingest`; anyone else is told who can.
 */
export function ContactImportForm({ canIngest }: { canIngest: boolean }) {
  return canIngest ? <ImportForm /> : <ImportNotAllowed />;
}

function ImportNotAllowed() {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Import contact attempts</CardTitle>
        <CardDescription>
          Attempts exported from a dialer or a CRM.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <p className="text-sm text-muted-foreground">
          Contact attempts are imported by owners, admins and analysts. Ask one
          of them to import the file.
        </p>
      </CardContent>
    </Card>
  );
}

function ImportForm() {
  const queryClient = useQueryClient();
  const fileId = useId();
  const [file, setFile] = useState<File | null>(null);
  // Remounts the file input, which empties it.
  const [picker, setPicker] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const [report, setReport] = useState<ContactImportOut | null>(null);
  const upload = useMutation({
    ...contactAttemptsImportMutation(),
    onSuccess: (data) => {
      // The attempts list, customers' contact history, customers a row
      // created and conflicts it recorded: all stale on other screens.
      invalidateAfter(queryClient, "contactAttemptsRecorded");
      setReport(data.data ?? null);
    },
    // A file the API cannot read (its type, header, rows or size) is a 422
    // whose detail says why.
    onError: (error) =>
      setNotice(fieldMessages(error).file ?? problemMessage(error)),
    // The browser sends the file as it was when chosen, and refuses one
    // edited since: importing again, a corrected file or the same one, starts
    // with choosing it again.
    onSettled: () => {
      setFile(null);
      setPicker((n) => n + 1);
    },
  });

  const onFileChange = (chosen: File | null) => {
    setFile(chosen);
    setNotice(null);
    setReport(null);
  };

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const problem = file
      ? importFileProblem(file)
      : "Choose a .csv or .jsonl file of contact attempts";
    setNotice(problem);
    if (file && !problem) {
      setReport(null);
      upload.mutate({ body: { file } });
    }
  };

  return (
    <div className="space-y-6">
      <form
        onSubmit={onSubmit}
        noValidate
        className="space-y-6"
        data-testid="contact-import-form"
      >
        <Card>
          <CardHeader>
            <CardTitle>Attempts</CardTitle>
            <CardDescription>
              Contact attempts exported from a dialer or a CRM. Each row is
              checked on its own: a bad row is reported, the rest are recorded.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid gap-6 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
            <Field>
              <FieldLabel htmlFor={fileId}>Attempts file</FieldLabel>
              <Input
                key={picker}
                id={fileId}
                type="file"
                accept={IMPORT_FILE_TYPES.join(",")}
                // A file chosen mid-import would sit beside the other file's report.
                disabled={upload.isPending}
                onChange={(e) => onFileChange(e.target.files?.[0] ?? null)}
              />
              <FieldDescription>
                CSV or JSONL, up to {IMPORT_MAX_ROWS.toLocaleString("en")} rows
                and {IMPORT_MAX_MIB} MiB.
              </FieldDescription>
            </Field>
            <ImportFormat />
          </CardContent>
        </Card>
        <div className="flex items-center gap-4">
          <Button type="submit" disabled={upload.isPending}>
            {upload.isPending ? "Importing…" : "Import attempts"}
          </Button>
          <output
            className="text-sm text-destructive"
            data-testid="import-notice"
          >
            {notice}
          </output>
          {/* Announces the outcome: the report below may start off screen. */}
          <output
            className="text-sm text-muted-foreground"
            data-testid="import-summary"
          >
            {report ? importSummary(report) : null}
          </output>
        </div>
      </form>
      {report ? <ImportReport report={report} /> : null}
    </div>
  );
}
