import type { CustomerRefIn, FormIn } from "@intentguard/api-client";
import { z } from "zod";
import { SCORING_CHANNELS } from "@/lib/communications";

/*
 * The score page's values (ADR-0034): the channel, the customer and campaign
 * every channel shares, and a feedback form's rating, rows and comment. The
 * bounds mirror `domain/feedback.py`; the API checks them again.
 */

export const MAX_FORM_ANSWERS = 20;
export const MAX_QUESTION_CHARS = 500;
export const MAX_ANSWER_CHARS = 5_000;
export const MAX_COMMENT_CHARS = 20_000;
export const MAX_RATING_SCALE = 100;
/** The scale a new form starts on; the person entering it can change it. */
export const DEFAULT_RATING_SCALE = "5";

export const NO_WORDS =
  "Add an answer or a comment: a rating alone is not scored.";
const WHOLE = /^\d+$/;

const answerSchema = z.object({
  question: z
    .string()
    .max(
      MAX_QUESTION_CHARS,
      `At most ${MAX_QUESTION_CHARS.toLocaleString("en")} characters`,
    ),
  answer: z
    .string()
    .max(
      MAX_ANSWER_CHARS,
      `At most ${MAX_ANSWER_CHARS.toLocaleString("en")} characters`,
    ),
});

export type AnswerRow = z.infer<typeof answerSchema>;

export const ingestSchema = z
  .object({
    channel: z.enum(SCORING_CHANNELS),
    product_code: z.string().min(1, "Choose a product"),
    // A model's name; empty: the campaign's model (ADR-0030).
    model: z.string().default(""),
    prompt_style: z.string().default(""),
    mid: z.string().max(32).default(""),
    phone: z.string().max(64).default(""),
    email: z.union([z.literal(""), z.email("Enter a valid email address")]),
    full_name: z.string().max(240).default(""),
    address: z.string().max(2000).default(""),
    date_of_call: z.string().max(40).default(""),
    /** An email file's sender, read by its preview: it names the customer when nothing else does. */
    sender: z.string().default(""),
    rating: z.string().default(""),
    max_rating: z.string().default(""),
    answers: z.array(answerSchema).max(MAX_FORM_ANSWERS),
    comment: z
      .string()
      .max(
        MAX_COMMENT_CHARS,
        `At most ${MAX_COMMENT_CHARS.toLocaleString("en")} characters`,
      )
      .default(""),
  })
  .superRefine((v, ctx) => {
    const named =
      v.mid !== "" || v.phone.replace(/\D/g, "").length >= 7 || v.email !== "";
    if (!named && !(v.channel === "email" && v.sender !== "")) {
      ctx.addIssue({
        code: "custom",
        message:
          "Identify the customer: a MID, a phone number or an email address",
        path: ["phone"],
      });
    }
    if (v.channel === "form") {
      checkForm(v, ctx);
    }
  });

export type IngestValues = z.input<typeof ingestSchema>;
export type IngestParsed = z.output<typeof ingestSchema>;

/** The fields the API's field errors may name, as the form calls them. */
export const FIELD_NAMES = [
  "product_code",
  "model",
  "prompt_style",
  "mid",
  "phone",
  "email",
  "full_name",
  "address",
  "date_of_call",
  "rating",
  "max_rating",
  "comment",
] as const;

export const EMPTY_ROW: AnswerRow = { question: "", answer: "" };

export const INGEST_DEFAULTS: IngestValues = {
  channel: "call",
  product_code: "",
  model: "",
  prompt_style: "",
  mid: "",
  phone: "",
  email: "",
  full_name: "",
  address: "",
  date_of_call: "",
  sender: "",
  rating: "",
  max_rating: DEFAULT_RATING_SCALE,
  answers: [EMPTY_ROW],
  comment: "",
};

type FormValues = Pick<
  IngestParsed,
  "rating" | "max_rating" | "answers" | "comment"
>;

/** A rating is a whole number within its scale; only words are scored (question 10). */
function checkForm(v: FormValues, ctx: z.RefinementCtx): void {
  const rating = v.rating.trim();
  const scale = v.max_rating.trim();
  if (rating !== "") {
    if (!WHOLE.test(rating)) {
      ctx.addIssue({
        code: "custom",
        message: "Enter a whole number",
        path: ["rating"],
      });
    }
    if (!WHOLE.test(scale) || !inRange(Number(scale), 1, MAX_RATING_SCALE)) {
      ctx.addIssue({
        code: "custom",
        message: `Enter the scale, from 1 to ${MAX_RATING_SCALE}`,
        path: ["max_rating"],
      });
    } else if (WHOLE.test(rating) && Number(rating) > Number(scale)) {
      ctx.addIssue({
        code: "custom",
        message: `At most ${Number(scale)}`,
        path: ["rating"],
      });
    }
  }
  if (!formHasWords(v.answers, v.comment)) {
    ctx.addIssue({ code: "custom", message: NO_WORDS, path: ["comment"] });
  }
}

function inRange(value: number, low: number, high: number): boolean {
  return value >= low && value <= high;
}

/** Whether a form holds words of the customer's: an answer or the comment. */
export function formHasWords(
  answers: readonly AnswerRow[],
  comment: string,
): boolean {
  return (
    comment.trim() !== "" || answers.some((row) => row.answer.trim() !== "")
  );
}

/** A form as sent, and the screen row each sent row came from. */
export interface SentForm {
  body: FormIn;
  /** `rows[i]` is the screen row of the `i`th row sent: blank rows are not sent. */
  rows: readonly number[];
}

/**
 * The form as `communications_create` takes it: the rating with its scale
 * (neither without a rating), and the rows that hold a question or an answer.
 */
export function formBody(v: FormValues): SentForm {
  const rating = v.rating.trim();
  const rows = v.answers.flatMap((row, index) =>
    row.question.trim() !== "" || row.answer.trim() !== "" ? [index] : [],
  );
  return {
    body: {
      rating: rating === "" ? null : Number(rating),
      max_rating: rating === "" ? null : Number(v.max_rating.trim()),
      answers: rows.map((index) => ({
        question: v.answers[index].question,
        answer: v.answers[index].answer,
      })),
      comment: v.comment,
    },
    rows,
  };
}

/** The customer as the JSON endpoint names it; blank identifiers are left out. */
export function customerRef(
  v: Pick<IngestParsed, "mid" | "phone" | "email" | "full_name" | "address">,
): CustomerRefIn {
  return {
    mid: v.mid || undefined,
    phone: v.phone || undefined,
    email: v.email || undefined,
    full_name: v.full_name,
    address: v.address,
  };
}

/** API fields the form holds under another name: a `.eml`'s Date is the date field. */
const FIELD_ALIASES: Readonly<Record<string, (typeof FIELD_NAMES)[number]>> = {
  event_time: "date_of_call",
};

/**
 * Where a field error from the API belongs on the form. A form's answers are
 * named by the row sent (`form.answers.3.answer`, or Pydantic's
 * `body.payload.form.answers.3.answer`), which `rows` maps to the row on
 * screen; other fields by their last part, if the form has one of that name.
 * Null: no field holds it, and the notice says it.
 */
export function formFieldOf(
  apiField: string,
  rows: readonly number[] = [],
): string | null {
  const row = /(?:^|\.)answers\.(\d+)\.(question|answer)$/.exec(apiField);
  if (row) {
    const shown = rows[Number(row[1])];
    return shown === undefined ? null : `answers.${shown}.${row[2]}`;
  }
  const last = apiField.split(".").pop() ?? apiField;
  if (Object.hasOwn(FIELD_ALIASES, last)) {
    return FIELD_ALIASES[last];
  }
  return (FIELD_NAMES as readonly string[]).includes(last) ? last : null;
}

/** The fields that name the customer, in the order the API reads them. */
const IDENTITY_LABELS = [
  ["mid", "MID"],
  ["phone", "phone"],
  ["email", "customer email"],
] as const;

/**
 * Who an email's customer is (ADR-0034): the sender, unless the form names a
 * MID, a phone or an email address, which the API then reads instead. Null
 * when the email file brought no sender.
 */
export function emailIdentityNote(
  v: Pick<IngestValues, "mid" | "phone" | "email">,
  sender: string,
): string | null {
  if (sender === "") {
    return null;
  }
  const named = IDENTITY_LABELS.filter(([name]) => (v[name] ?? "").trim());
  if (named.length === 0) {
    return `The sender, ${sender}, names the customer.`;
  }
  const fields = named.map(([, label]) => label);
  const list =
    fields.length === 1
      ? fields[0]
      : `${fields.slice(0, -1).join(", ")} and ${fields.at(-1)}`;
  return `The ${list} entered here name${fields.length === 1 ? "s" : ""} the customer, not the sender (${sender}); clear ${fields.length === 1 ? "it" : "them"} to use the sender.`;
}

/** The largest files the API reads: a transcript (`MAX_TRANSCRIPT_BYTES`) and an email (`MAX_EML_BYTES`). */
export const MAX_TRANSCRIPT_BYTES = 200 * 1024;
export const MAX_EMAIL_BYTES = 1024 * 1024;

/** Why a file is refused before it is sent, or null when it may be. */
export function fileSizeProblem(
  file: Pick<File, "size">,
  kind: "transcript" | "email",
): string | null {
  if (kind === "email") {
    return file.size > MAX_EMAIL_BYTES
      ? "The email is larger than 1 MiB: it cannot be scored."
      : null;
  }
  return file.size > MAX_TRANSCRIPT_BYTES
    ? "The transcript is larger than 200 KiB: it cannot be scored."
    : null;
}
