import { describe, expect, it } from "vitest";
import {
  emailIdentityNote,
  fileSizeProblem,
  formBody,
  formFieldOf,
  formHasWords,
  INGEST_DEFAULTS,
  ingestSchema,
  MAX_FORM_ANSWERS,
  NO_WORDS,
} from "./ingest-values";

const NAMED = { ...INGEST_DEFAULTS, product_code: "gold-card" };

function issues(values: Record<string, unknown>) {
  const parsed = ingestSchema.safeParse(values);
  return parsed.success
    ? []
    : parsed.error.issues.map((i) => [i.path.join("."), i.message]);
}

describe("ingestSchema", () => {
  it("needs the customer named, unless an email file's sender names them", () => {
    const identify = [
      "phone",
      "Identify the customer: a MID, a phone number or an email address",
    ];
    expect(issues(NAMED)).toEqual([identify]);
    expect(
      issues({ ...NAMED, channel: "email", sender: "a@example.com" }),
    ).toEqual([]);
    // The sender names no one on another channel.
    expect(
      issues({ ...NAMED, channel: "call", sender: "a@example.com" }),
    ).toEqual([identify]);
    expect(issues({ ...NAMED, mid: "MID-000001" })).toEqual([]);
  });

  it("checks a form only on the form channel", () => {
    const form = { ...NAMED, mid: "MID-000001", channel: "form" };
    // No words: a rating alone is not scored (question 10).
    expect(issues({ ...form, rating: "4" })).toEqual([["comment", NO_WORDS]]);
    expect(issues({ ...form, rating: "4", comment: "Fine." })).toEqual([]);
    expect(issues({ ...form, rating: "6", comment: "Fine." })).toEqual([
      ["rating", "At most 5"],
    ]);
    expect(issues({ ...form, rating: "4.5", comment: "Fine." })).toEqual([
      ["rating", "Enter a whole number"],
    ]);
    expect(
      issues({ ...form, rating: "40", max_rating: "101", comment: "Fine." }),
    ).toEqual([["max_rating", "Enter the scale, from 1 to 100"]]);
    // No rating: the scale is not read.
    expect(issues({ ...form, max_rating: "", comment: "Fine." })).toEqual([]);
    expect(
      issues({
        ...form,
        answers: Array.from({ length: MAX_FORM_ANSWERS + 1 }, () => ({
          question: "",
          answer: "Yes",
        })),
      }).map(([path]) => path),
    ).toEqual(["answers"]);
    // The call's own values carry no form to check.
    expect(issues({ ...form, channel: "call", rating: "4" })).toEqual([]);
  });
});

describe("formBody", () => {
  it("sends the rating with its scale, and the rows that hold words, with the screen row of each", () => {
    expect(
      formBody({
        rating: " 3 ",
        max_rating: "10",
        answers: [
          { question: "", answer: "" },
          { question: "How was it?", answer: "Good." },
          { question: "", answer: "" },
          { question: "Anything else?", answer: "" },
        ],
        comment: "Thanks",
      }),
    ).toEqual({
      body: {
        rating: 3,
        max_rating: 10,
        answers: [
          { question: "How was it?", answer: "Good." },
          { question: "Anything else?", answer: "" },
        ],
        comment: "Thanks",
      },
      rows: [1, 3],
    });
  });

  it("sends no scale without a rating", () => {
    expect(
      formBody({ rating: "", max_rating: "5", answers: [], comment: "Hi" })
        .body,
    ).toMatchObject({ rating: null, max_rating: null });
  });

  it("says whether a form holds the customer's words", () => {
    expect(formHasWords([{ question: "Q?", answer: " " }], "")).toBe(false);
    expect(formHasWords([{ question: "", answer: "Yes" }], "")).toBe(true);
    expect(formHasWords([], "Stop calling")).toBe(true);
  });
});

describe("formFieldOf", () => {
  it("puts the API's field errors on the form's fields, a row on the row it was sent from", () => {
    const rows = [1, 3, 4, 7];
    expect(formFieldOf("form.answers.3.answer", rows)).toBe("answers.7.answer");
    expect(formFieldOf("form.answers.0.question", rows)).toBe(
      "answers.1.question",
    );
    // Pydantic names the body too.
    expect(formFieldOf("body.payload.form.answers.1.answer", rows)).toBe(
      "answers.3.answer",
    );
    // A row that was not sent is no row of the form's.
    expect(formFieldOf("form.answers.9.answer", rows)).toBeNull();
    expect(formFieldOf("form.rating")).toBe("rating");
    expect(formFieldOf("form.max_rating")).toBe("max_rating");
    expect(formFieldOf("customer.email")).toBe("email");
    expect(formFieldOf("phone")).toBe("phone");
    // An email's Date is the date field.
    expect(formFieldOf("event_time")).toBe("date_of_call");
    // Said in the notice instead: no field of the form holds them.
    expect(formFieldOf("form")).toBeNull();
    expect(formFieldOf("text")).toBeNull();
    expect(formFieldOf("file")).toBeNull();
    expect(formFieldOf("channel")).toBeNull();
    expect(formFieldOf("constructor")).toBeNull();
  });
});

describe("emailIdentityNote", () => {
  const none = { mid: "", phone: "", email: "" };

  it("names the sender when nothing else names the customer", () => {
    expect(emailIdentityNote(none, "asha@example.com")).toBe(
      "The sender, asha@example.com, names the customer.",
    );
    // No sender: nothing to say.
    expect(emailIdentityNote(none, "")).toBeNull();
    expect(emailIdentityNote({ ...none, mid: "MID-1" }, "")).toBeNull();
  });

  it("names the fields that win over the sender, as the API reads them", () => {
    expect(emailIdentityNote({ ...none, mid: "MID-1" }, "a@example.com")).toBe(
      "The MID entered here names the customer, not the sender (a@example.com); clear it to use the sender.",
    );
    expect(
      emailIdentityNote(
        { mid: "MID-1", phone: "+91 98765 43210", email: "b@example.com" },
        "a@example.com",
      ),
    ).toBe(
      "The MID, phone and customer email entered here name the customer, not the sender (a@example.com); clear them to use the sender.",
    );
    // Blank space names no one.
    expect(emailIdentityNote({ ...none, phone: "  " }, "a@example.com")).toBe(
      "The sender, a@example.com, names the customer.",
    );
  });
});

describe("fileSizeProblem", () => {
  it("refuses what the API would refuse for its size", () => {
    expect(fileSizeProblem({ size: 200 * 1024 }, "transcript")).toBeNull();
    expect(fileSizeProblem({ size: 200 * 1024 + 1 }, "transcript")).toBe(
      "The transcript is larger than 200 KiB: it cannot be scored.",
    );
    expect(fileSizeProblem({ size: 1024 * 1024 }, "email")).toBeNull();
    expect(fileSizeProblem({ size: 1024 * 1024 + 1 }, "email")).toBe(
      "The email is larger than 1 MiB: it cannot be scored.",
    );
  });
});
