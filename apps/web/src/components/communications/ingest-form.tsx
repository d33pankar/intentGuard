"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  type CommunicationsCreateResponse,
  campaignsListOptions,
  communicationsCreateMutation,
  communicationsExtractMutation,
  communicationsUploadMutation,
  type ExtractOut,
  modelsListOptions,
  productsListOptions,
} from "@intentguard/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { type FieldPath, useForm } from "react-hook-form";
import { FeedbackFormCard } from "@/components/communications/feedback-form-card";
import { IngestCustomerCard } from "@/components/communications/ingest-customer-card";
import { IngestTextCard } from "@/components/communications/ingest-text-card";
import {
  customerRef,
  fileSizeProblem,
  formBody,
  formFieldOf,
  INGEST_DEFAULTS,
  type IngestParsed,
  type IngestValues,
  ingestSchema,
} from "@/components/communications/ingest-values";
import { NoticeText } from "@/components/review/conflict-link";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  identityConflictId,
  type Notice,
  problemCode,
  problemFields,
  problemMessage,
  textNotice,
} from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  channelName,
  isScoringChannel,
  SCORING_CHANNELS,
  type ScoringChannel,
} from "@/lib/communications";

const WAIT_SECONDS = 8;
const EMAIL_SUFFIX = ".eml";

type TextChannel = Exclude<ScoringChannel, "form">;
const TEXT_CHANNELS = [
  "call",
  "email",
] as const satisfies readonly TextChannel[];

/**
 * What one text channel holds: its file or its pasted text, the file's
 * preview, and a counter that empties the file input when the file is
 * dropped (an input cannot be told which file it shows).
 */
interface ChannelText {
  file: File | null;
  pasted: string;
  preview: ExtractOut | null;
  picker: number;
}

const NO_TEXT: ChannelText = {
  file: null,
  pasted: "",
  preview: null,
  picker: 0,
};

/** What a text channel says when nothing was given to score. */
const MISSING_TEXT: Readonly<Record<TextChannel, string>> = {
  call: "Add a transcript: choose a .txt file or paste the text.",
  email: "Add the email: choose a .eml file or paste the customer's reply.",
};

/** The fields a `.eml` names for itself: an earlier submission's values must not win over its sender and Date. */
const EMAIL_OWN_FIELDS = [
  "mid",
  "phone",
  "email",
  "full_name",
  "address",
  "date_of_call",
] as const;

function fileFromText(text: string, channel: TextChannel): File {
  const name =
    channel === "email" ? "pasted-email.txt" : "pasted-transcript.txt";
  return new File([text], name, { type: "text/plain" });
}

function isEmailFile(file: File): boolean {
  return file.name.toLowerCase().endsWith(EMAIL_SUFFIX);
}

/** Why a file cannot be scored on `channel`, or null. */
function fileProblem(channel: TextChannel, file: File): string | null {
  if (channel === "email" && !isEmailFile(file)) {
    return "Choose a .eml file, or paste the customer's reply.";
  }
  if (channel === "call" && isEmailFile(file)) {
    return "A .eml file is an email: score it on the Email tab.";
  }
  return fileSizeProblem(file, channel === "email" ? "email" : "transcript");
}

/** Refusals the page explains in its own words: what happened and what to do. */
const EXPLAINED: Readonly<Record<string, string>> = {
  // Both file endpoints and the JSON one count as writes (429, Retry-After).
  rate_limited:
    "Too many submissions for now: wait a minute, then try again. Nothing was stored.",
  // The role changed while the page was open: it is shown only to those who may.
  forbidden:
    "Your role cannot score communications (communications.ingest): ask an owner or an admin.",
  email_stored_for_another_customer:
    "This email is already stored for another customer, and an email is stored once. Leave the MID, phone and customer email empty so its sender names the customer, or find the stored email under Communications.",
};

/**
 * A refusal's notice: the page's explanation of a refusal it knows, else the
 * problem's words, then what its fields say that no field of the form shows
 * (a Pydantic 422 names only "Validation failed"). An identity conflict
 * links to the conflict it was recorded as.
 */
function refusalText(
  error: unknown,
  unmatched: readonly { field: string; message: string }[],
): Notice {
  const code = problemCode(error) ?? "";
  if (Object.hasOwn(EXPLAINED, code)) {
    return { message: EXPLAINED[code], conflictId: null };
  }
  const message = problemMessage(error);
  const extra = unmatched
    .filter((f) => !message.includes(f.message))
    .map((f) => `${f.field.split(".").pop() ?? f.field}: ${f.message}`);
  return {
    message: extra.length > 0 ? `${message} (${extra.join("; ")})` : message,
    conflictId: identityConflictId(error),
  };
}

/**
 * "Score a communication" (ADR-0034): a call's transcript or an email (a
 * `.eml`, previewed, or the reply pasted) goes to `communications_upload`; a
 * feedback form to `communications_create`. Every channel shares the
 * customer, the product and the model, and one ingest stores them. Each
 * tab keeps what was entered on it while another is open.
 */
export function IngestForm() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [texts, setTexts] = useState<Record<TextChannel, ChannelText>>({
    call: NO_TEXT,
    email: NO_TEXT,
  });
  const [notice, setNotice] = useState<Notice | null>(null);
  // The file each preview is read from: a preview of an earlier one is dropped.
  const previewed = useRef<Record<TextChannel, File | null>>({
    call: null,
    email: null,
  });
  // The screen row of each form row sent: the API names rows as sent.
  const sentRows = useRef<readonly number[]>([]);
  // Always current when the form opens: a product created a moment ago must be offered.
  const products = useQuery({
    ...productsListOptions({ query: { include_archived: false } }),
    staleTime: 0,
  });
  const models = useQuery({ ...modelsListOptions(), staleTime: 0 });
  // The campaigns' current models: the hint says which one scores (ADR-0030).
  const campaigns = useQuery({
    ...campaignsListOptions({ query: {} }),
    staleTime: 0,
  });
  const form = useForm<IngestValues, unknown, IngestParsed>({
    resolver: zodResolver(ingestSchema),
    defaultValues: INGEST_DEFAULTS,
  });
  const channel = form.watch("channel");

  const update = (text: TextChannel, change: Partial<ChannelText>) =>
    setTexts((all) => ({ ...all, [text]: { ...all[text], ...change } }));

  /** Drops a channel's file and its preview; an email's sender goes with it. */
  const dropFile = (text: TextChannel, emptyInput: boolean) => {
    previewed.current[text] = null;
    setTexts((all) => ({
      ...all,
      [text]: {
        ...all[text],
        file: null,
        preview: null,
        picker: all[text].picker + (emptyInput ? 1 : 0),
      },
    }));
    if (text === "email") {
      form.setValue("sender", "");
    }
  };

  /** Fills what a transcript's preview found into the fields still empty. */
  const prefill = (text: TextChannel, found: ExtractOut) => {
    const value = (name: string) => found.fields[name]?.value ?? "";
    // An email's sender and Date are the API's to apply (ADR-0034): copied
    // here, the sender would be named as the customer's address and the date
    // would lose the time of day.
    const fill: Partial<Record<keyof IngestValues, string>> =
      text === "email"
        ? {}
        : {
            full_name: value("customer_name"),
            phone: value("customer_phone"),
            email: value("customer_email"),
            address: value("customer_address"),
            date_of_call: value("date_of_call"),
          };
    for (const [name, v] of Object.entries(fill)) {
      const key = name as keyof IngestValues;
      if (v && form.getValues(key) === "") {
        form.setValue(key, v);
      }
    }
    const code = value("product_id");
    if (code && form.getValues("product_code") === "") {
      form.setValue("product_code", code);
    }
    if (text === "email") {
      form.setValue("sender", found.email?.sender ?? "");
    }
  };

  /** The text channel a preview was read for, if its file is still the one held. */
  const previewedFor = (file: Blob | File): TextChannel | null =>
    TEXT_CHANNELS.find((text) => previewed.current[text] === file) ?? null;

  const extract = useMutation({
    ...communicationsExtractMutation(),
    onSuccess: (data, variables) => {
      const text = previewedFor(variables.body.file);
      const found = data.data;
      if (text === null || !found) {
        return;
      }
      update(text, { preview: found });
      prefill(text, found);
    },
    onError: (error, variables) => {
      if (previewedFor(variables.body.file) !== null) {
        setNotice(refusalText(error, []));
      }
    },
  });

  const scored = (data: CommunicationsCreateResponse) => {
    // Other screens list communications, customers and decisions, and the
    // dashboard counts them: all stale before the next screen opens.
    invalidateAfter(queryClient, "ingest");
    const id = data.data?.communication.id;
    if (id) {
      router.push(`/communications/${id}`);
    }
  };

  const refused = (error: unknown) => {
    if (problemCode(error) === "identity_conflict") {
      // Refused, but recorded for review: the queue's conflicts tab and
      // the customers screen list it.
      invalidateAfter(queryClient, "identityConflict");
    }
    const unmatched: { field: string; message: string }[] = [];
    let matched = 0;
    for (const problem of problemFields(error)) {
      const name = formFieldOf(problem.field, sentRows.current);
      if (name) {
        form.setError(name as FieldPath<IngestValues>, {
          message: problem.message,
        });
        matched += 1;
      } else {
        unmatched.push(problem);
      }
    }
    if (matched === 0 || unmatched.length > 0) {
      setNotice(refusalText(error, unmatched));
    }
  };

  const upload = useMutation({
    ...communicationsUploadMutation(),
    onSuccess: scored,
    onError: refused,
  });
  const create = useMutation({
    ...communicationsCreateMutation(),
    onSuccess: scored,
    onError: refused,
  });
  const submitting = upload.isPending || create.isPending;

  /** A switch keeps every tab's text; what was said about the last one goes. */
  const chooseChannel = (next: ScoringChannel) => {
    if (next === channel) {
      return;
    }
    setNotice(null);
    form.clearErrors();
    form.setValue("channel", next);
  };

  const onFileChange = (text: TextChannel, chosen: File | null) => {
    setNotice(null);
    if (!chosen) {
      // A cancelled picker: the file goes, the pasted text stays.
      dropFile(text, false);
      return;
    }
    const problem = fileProblem(text, chosen);
    if (problem) {
      dropFile(text, true);
      setNotice(textNotice(problem));
      return;
    }
    if (text === "email") {
      // The sender and the Date name the customer and the time unless the
      // member enters others after choosing the file.
      for (const name of EMAIL_OWN_FIELDS) {
        form.setValue(name, "");
      }
      form.clearErrors([...EMAIL_OWN_FIELDS]);
      form.setValue("sender", "");
    }
    previewed.current[text] = chosen;
    update(text, { file: chosen, pasted: "", preview: null });
    extract.mutate({ body: { file: chosen } });
  };

  const onPastedChange = (text: TextChannel, pasted: string) => {
    if (texts[text].file) {
      dropFile(text, true);
    }
    update(text, { pasted });
  };

  /** A pasted transcript is previewed for its header fields; a pasted reply is not. */
  const onPastedBlur = () => {
    const { file, pasted } = texts.call;
    if (!file && pasted.trim()) {
      setNotice(null);
      const chosen = fileFromText(pasted, "call");
      previewed.current.call = chosen;
      extract.mutate({ body: { file: chosen } });
    }
  };

  /** The channel's text as the upload sends it, or why it cannot be sent. */
  const textOf = (text: TextChannel): File | string => {
    const { file, pasted } = texts[text];
    if (file) {
      return file;
    }
    if (!pasted.trim()) {
      return MISSING_TEXT[text];
    }
    const chosen = fileFromText(pasted, text);
    return fileSizeProblem(chosen, "transcript") ?? chosen;
  };

  const onSubmit = form.handleSubmit((values) => {
    const common = {
      product_code: values.product_code,
      model: values.model || undefined,
      prompt_style: (values.model && values.prompt_style) || undefined,
      date_of_call: values.date_of_call || undefined,
    };
    if (values.channel === "form") {
      setNotice(null);
      const sent = formBody(values);
      sentRows.current = sent.rows;
      create.mutate({
        body: { ...common, form: sent.body, customer: customerRef(values) },
        query: { wait: WAIT_SECONDS },
      });
      return;
    }
    const chosen = textOf(values.channel);
    if (typeof chosen === "string") {
      setNotice(textNotice(chosen));
      return;
    }
    setNotice(null);
    sentRows.current = [];
    upload.mutate({
      body: {
        ...common,
        file: chosen,
        channel: values.channel,
        mid: values.mid || undefined,
        phone: values.phone || undefined,
        email: values.email || undefined,
        full_name: values.full_name,
        address: values.address,
      },
      query: { wait: WAIT_SECONDS },
    });
  });

  const reading = (text: TextChannel) =>
    extract.isPending &&
    extract.variables?.body.file === previewed.current[text];

  return (
    <form
      onSubmit={onSubmit}
      noValidate
      className="space-y-6"
      data-testid="ingest-form"
    >
      <Tabs
        value={channel}
        onValueChange={(next) => {
          if (typeof next === "string" && isScoringChannel(next)) {
            chooseChannel(next);
          }
        }}
        className="gap-4"
      >
        <TabsList aria-label="Channel">
          {SCORING_CHANNELS.map((c) => (
            <TabsTrigger key={c} value={c}>
              {channelName(c)}
            </TabsTrigger>
          ))}
        </TabsList>
        {/* Kept mounted: a file input shows its file only while it lives. */}
        {TEXT_CHANNELS.map((text) => (
          <TabsContent key={text} value={text} keepMounted>
            <IngestTextCard
              channel={text}
              pasted={texts[text].pasted}
              fileKey={texts[text].picker}
              reading={reading(text)}
              preview={texts[text].preview}
              onFileChange={(chosen) => onFileChange(text, chosen)}
              onPastedChange={(pasted) => onPastedChange(text, pasted)}
              onPastedBlur={text === "call" ? onPastedBlur : undefined}
            />
          </TabsContent>
        ))}
        <TabsContent value="form" keepMounted>
          <FeedbackFormCard form={form} />
        </TabsContent>
      </Tabs>

      <IngestCustomerCard
        form={form}
        channel={channel}
        products={products.data?.data ?? []}
        models={models.data?.data ?? []}
        campaigns={campaigns.data?.data ?? []}
      />

      <div className="flex items-center gap-4">
        <Button type="submit" disabled={submitting}>
          {submitting ? "Scoring…" : "Score the communication"}
        </Button>
        <output
          className="text-sm text-destructive"
          data-testid="ingest-notice"
        >
          <NoticeText notice={notice} />
        </output>
      </div>
    </form>
  );
}
