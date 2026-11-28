import type { AssessmentOut } from "@intentguard/api-client";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { formatDate } from "@/lib/format";
import {
  AssessmentCard,
  EvidenceCard,
  type StoredTranscript,
  TranscriptCard,
} from "./communication-cards";

const STORED: StoredTranscript = {
  channel: "call",
  has_text: true,
  text: "Agent: Hello\nCustomer: Yes, send me the details",
  text_chars: 48,
  source: "ui",
  text_purged_at: null,
  masked: false,
  form_rating: null,
  form_max_rating: null,
  email_attachments: null,
  email_quoted_lines: null,
};

/** The communication after the retention purge: text gone, when recorded. */
const PURGED_AT = "2026-11-01T03:30:00Z";
const PURGED: StoredTranscript = {
  ...STORED,
  has_text: false,
  text: null,
  text_purged_at: PURGED_AT,
};

const MASKED_NOTE =
  "Phones and emails were replaced with [phone] and [email] on receipt.";

describe("TranscriptCard", () => {
  it("shows the transcript as stored, with its size and source", () => {
    render(<TranscriptCard communication={STORED} />);

    expect(screen.getByTestId("transcript")).toHaveTextContent(
      "Customer: Yes, send me the details",
    );
    expect(
      screen.getByText("48 characters · submitted via ui"),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("transcript-purged")).toBeNull();
  });

  it("says when retention removed the text, where the transcript would be", () => {
    render(<TranscriptCard communication={PURGED} />);

    const notice = screen.getByTestId("transcript-purged");
    expect(notice).toHaveTextContent(
      `Text removed by retention on ${formatDate(PURGED_AT)}.`,
    );
    expect(within(notice).getByText(formatDate(PURGED_AT))).toHaveAttribute(
      "datetime",
      PURGED_AT,
    );
    expect(screen.queryByTestId("transcript")).toBeNull();
    // What the purge leaves is said once, beside the source.
    expect(
      screen.getByText(
        "Submitted via ui; the hash, the assessments and the decisions remain.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/48 characters/)).toBeNull();
  });

  it("says the text was removed by retention when no date is recorded", () => {
    render(
      <TranscriptCard communication={{ ...PURGED, text_purged_at: null }} />,
    );

    const notice = screen.getByTestId("transcript-purged");
    expect(notice).toHaveTextContent(/^Text removed by retention\.$/);
    expect(notice.querySelector("time")).toBeNull();
  });

  it("flags a transcript stored with phones and emails masked", () => {
    render(<TranscriptCard communication={{ ...STORED, masked: true }} />);

    expect(screen.getByTestId("transcript-masked")).toHaveTextContent(
      /^Identifiers masked$/,
    );
    expect(screen.getByText(MASKED_NOTE)).toBeInTheDocument();
  });

  it("keeps the masked badge after retention removed the text", () => {
    render(<TranscriptCard communication={{ ...PURGED, masked: true }} />);

    expect(screen.getByTestId("transcript-masked")).toBeInTheDocument();
    expect(screen.getByTestId("transcript-purged")).toBeInTheDocument();
  });

  it("gives a transcript stored as received no badge", () => {
    render(<TranscriptCard communication={STORED} />);

    expect(screen.queryByTestId("transcript-masked")).toBeNull();
    expect(screen.queryByText(MASKED_NOTE)).toBeNull();
  });

  it.each([
    ["call", "Call transcript"],
    ["email", "Email reply"],
    ["form", "Feedback form"],
    ["chat", "Chat transcript"],
    // A channel the screens do not know yet.
    ["sms", "Transcript"],
  ])("titles a %s's text card %s", (channel, title) => {
    render(<TranscriptCard communication={{ ...STORED, channel }} />);

    expect(screen.getByTestId("text-card-title")).toHaveTextContent(
      new RegExp(`^${title}$`),
    );
  });

  it("shows a form's rating, stored and never scored", () => {
    const form = {
      ...STORED,
      channel: "form",
      text: "Agent: How was the call?\nCustomer: Too long.",
      form_rating: 2,
      form_max_rating: 5,
    };
    const { rerender } = render(<TranscriptCard communication={form} />);

    expect(screen.getByTestId("form-rating")).toHaveTextContent(
      "Rating 2 out of 5 · stored as a number, not scored",
    );
    // A rating without its scale; a form with none says nothing of it.
    rerender(
      <TranscriptCard communication={{ ...form, form_max_rating: null }} />,
    );
    expect(screen.getByTestId("form-rating")).toHaveTextContent("Rating 2 ·");
    rerender(
      <TranscriptCard
        communication={{ ...form, form_rating: null, form_max_rating: null }}
      />,
    );
    expect(screen.queryByTestId("form-rating")).toBeNull();
  });

  it("counts the lines an email's reply left out, never showing them", () => {
    const email = { ...STORED, channel: "email", email_quoted_lines: 4 };
    const { rerender } = render(<TranscriptCard communication={email} />);

    expect(screen.getByTestId("email-quoted-lines")).toHaveTextContent(
      "4 lines of quoted thread or signature left out · counted, never stored",
    );
    rerender(
      <TranscriptCard communication={{ ...email, email_quoted_lines: 1 }} />,
    );
    expect(screen.getByTestId("email-quoted-lines")).toHaveTextContent(
      /^1 line of quoted thread/,
    );
    rerender(
      <TranscriptCard communication={{ ...email, email_quoted_lines: 0 }} />,
    );
    expect(screen.getByTestId("email-quoted-lines")).toHaveTextContent(
      /^Nothing quoted left out$/,
    );
    // A call never carries the count.
    rerender(
      <TranscriptCard communication={{ ...STORED, email_quoted_lines: 4 }} />,
    );
    expect(screen.queryByTestId("email-quoted-lines")).toBeNull();
  });

  it("counts an email's attachments, which are never stored", () => {
    const email = { ...STORED, channel: "email", email_attachments: 2 };
    const { rerender } = render(<TranscriptCard communication={email} />);

    expect(screen.getByTestId("email-attachments")).toHaveTextContent(
      "2 attachments · counted, never read or stored",
    );
    rerender(
      <TranscriptCard communication={{ ...email, email_attachments: 1 }} />,
    );
    expect(screen.getByTestId("email-attachments")).toHaveTextContent(
      /^1 attachment · counted/,
    );
    rerender(
      <TranscriptCard communication={{ ...email, email_attachments: 0 }} />,
    );
    expect(screen.getByTestId("email-attachments")).toHaveTextContent(
      /^No attachments$/,
    );
    // Pasted email text carries no count; a call never does.
    rerender(
      <TranscriptCard communication={{ ...email, email_attachments: null }} />,
    );
    expect(screen.queryByTestId("email-attachments")).toBeNull();
    rerender(<TranscriptCard communication={STORED} />);
    expect(screen.queryByTestId("email-attachments")).toBeNull();
    expect(screen.queryByTestId("form-rating")).toBeNull();
  });
});

describe("AssessmentCard", () => {
  it("names the model version that scored the call, linked to its page", () => {
    render(
      <AssessmentCard
        assessment={{
          id: "a1",
          communication_id: "k1",
          created_at: "2026-11-01T08:00:00Z",
          evidence: { verdict: "Interested", cues: [] },
          guard: "",
          insufficient_signal: false,
          label: "INTERESTED",
          latency_ms: 3,
          model_version: {
            id: "m9",
            kind: "linear",
            name: "demo-tfidf",
            version: "wts-train-1",
          },
          opt_out_detected: false,
          policy_id: "p1",
          prompt_style: "",
          score: 0.9,
          calibrated_score: null,
          scored_scope: "customer",
        }}
      />,
    );

    const model = screen.getByTestId("assessment-model");
    expect(model).toHaveTextContent(/^demo-tfidf wts-train-1$/);
    expect(
      within(model).getByRole("link", { name: "demo-tfidf wts-train-1" }),
    ).toHaveAttribute("href", "/models/m9");
  });
});

describe("AssessmentCard's calibrated score", () => {
  const scored: AssessmentOut = {
    id: "a1",
    communication_id: "k1",
    created_at: "2026-11-01T08:00:00Z",
    evidence: { verdict: "Interested", cues: [] },
    guard: "",
    insufficient_signal: false,
    label: "INTERESTED",
    latency_ms: 3,
    model_version: {
      id: "m1",
      kind: "baseline",
      name: "baseline",
      version: "1.0",
    },
    opt_out_detected: false,
    policy_id: "p1",
    prompt_style: "",
    score: 0.9,
    calibrated_score: null,
    scored_scope: "customer",
  };

  it("shows the calibrated score when the model has a calibration", () => {
    render(
      <AssessmentCard assessment={{ ...scored, calibrated_score: 0.74 }} />,
    );

    expect(screen.getByTestId("assessment-calibrated-score")).toHaveTextContent(
      "0.74 · the model's calibration applied to its score",
    );
  });

  it("shows none when the model has no calibration", () => {
    render(<AssessmentCard assessment={scored} />);

    expect(screen.queryByTestId("assessment-calibrated-score")).toBeNull();
  });
});

describe("EvidenceCard", () => {
  function assessment(evidence: AssessmentOut["evidence"]): AssessmentOut {
    return {
      id: "a1",
      communication_id: "k1",
      created_at: "2026-11-01T08:00:00Z",
      evidence,
      guard: "",
      insufficient_signal: false,
      label: "INTERESTED",
      latency_ms: 3,
      model_version: {
        id: "mv1",
        kind: "baseline",
        name: "baseline",
        version: "1.0",
      },
      opt_out_detected: false,
      policy_id: "p1",
      prompt_style: "",
      score: 0.9,
      calibrated_score: null,
      scored_scope: "customer",
    };
  }
  const CUES = [
    { cue: "send me", speaker: "Customer", quote: "", strong: true },
  ];

  it("says the cues quote who said what", () => {
    render(
      <EvidenceCard
        assessment={assessment({
          verdict: "Interested",
          cues: [{ ...CUES[0], quote: "Yes, send me the details" }],
        })}
      />,
    );

    expect(
      screen.getByText("Grounded in the text; cues quote who said what."),
    ).toBeInTheDocument();
  });

  it("says the cues only name who said what once the quotes are gone", () => {
    render(
      <EvidenceCard
        assessment={assessment({
          verdict: "Interested",
          cues: CUES,
          redacted: true,
        })}
      />,
    );

    expect(
      screen.getByText("Grounded in the text; cues name who said what."),
    ).toBeInTheDocument();
    expect(screen.getByTestId("evidence-redacted")).toBeInTheDocument();
  });
});
