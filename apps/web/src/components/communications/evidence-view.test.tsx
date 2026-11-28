import type { CueHit, Evidence } from "@intentguard/api-client";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { EvidenceView } from "./evidence-view";

const BUSY = "I'm too busy, and I already have two cards.";

function evidence(cues: CueHit[]): Evidence {
  return {
    schema_version: 1,
    verdict: "Zero-shot P(interested)=0.08 vs P(disengaged)=0.92",
    guard: null,
    prompt: [],
    cues,
    excerpt: `Customer: ${BUSY}`,
  };
}

describe("evidence view", () => {
  it("groups strong cues that share a speaker and a quote into one card", () => {
    render(
      <EvidenceView
        evidence={evidence([
          { cue: "busy", speaker: "Customer", quote: BUSY, strong: true },
          { cue: "yes", speaker: "Customer", quote: BUSY, strong: false },
          {
            cue: "already have",
            speaker: "Customer",
            quote: BUSY,
            strong: true,
          },
          // Same words from another speaker, or from nobody, stay separate.
          { cue: "no need", speaker: "Agent", quote: BUSY, strong: true },
          { cue: "not now", speaker: "", quote: BUSY, strong: true },
        ])}
      />,
    );
    const cards = screen.getAllByRole("listitem");
    expect(cards).toHaveLength(3);
    expect(cards[0]).toHaveTextContent(
      "Customer said · cues “busy”, “already have”",
    );
    expect(within(cards[0]).getAllByText(`“${BUSY}”`)).toHaveLength(1);
    expect(cards[1]).toHaveTextContent("Agent said · cue “no need”");
    expect(cards[2]).toHaveTextContent("Found · cue “not now”");
    expect(
      screen.getByText("Weak mentions (not intent evidence): yes"),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Excerpt:/)).not.toBeInTheDocument();
  });

  it("keeps the single-cue wording", () => {
    render(
      <EvidenceView
        evidence={evidence([
          {
            cue: "send me",
            speaker: "Customer",
            quote: "Please send me the brochure.",
            strong: true,
          },
        ])}
      />,
    );
    const card = screen.getByRole("listitem");
    expect(card).toHaveTextContent("Customer said · cue “send me”");
    expect(card).toHaveTextContent("“Please send me the brochure.”");
    expect(card.textContent).not.toMatch(/cues/);
  });

  it("names the cues and who said them, without quotes, once retention removed the text", () => {
    render(
      <EvidenceView
        evidence={{
          ...evidence([
            { cue: "busy", speaker: "Customer", quote: "", strong: true },
            {
              cue: "already have",
              speaker: "Customer",
              quote: "",
              strong: true,
            },
            { cue: "no need", speaker: "Agent", quote: "", strong: true },
            { cue: "yes", speaker: "Customer", quote: "", strong: false },
          ]),
          excerpt: "",
          redacted: true,
        }}
      />,
    );

    const cards = screen.getAllByRole("listitem");
    expect(cards).toHaveLength(2);
    // The cue words and the speaker stay; nothing is quoted.
    expect(cards[0]).toHaveTextContent(
      /^Customer said · cues “busy”, “already have”$/,
    );
    expect(cards[1]).toHaveTextContent(/^Agent said · cue “no need”$/);
    expect(
      screen.getByText("Quotes removed by retention."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Weak mentions (not intent evidence): yes"),
    ).toBeInTheDocument();
  });

  it("shows no excerpt once redacted, and still says why", () => {
    render(
      <EvidenceView
        evidence={{
          ...evidence([]),
          // Never sent with redacted evidence; shown nowhere if it were.
          excerpt: `Customer: ${BUSY}`,
          redacted: true,
        }}
      />,
    );

    expect(screen.queryByText(/Excerpt:/)).toBeNull();
    expect(screen.queryByText(BUSY, { exact: false })).toBeNull();
    expect(
      screen.getByText("Quotes removed by retention."),
    ).toBeInTheDocument();
  });

  it("says nothing about retention while the quotes are there", () => {
    render(<EvidenceView evidence={{ ...evidence([]), redacted: false }} />);

    expect(screen.getByText(/Excerpt:/)).toBeInTheDocument();
    expect(screen.queryByText("Quotes removed by retention.")).toBeNull();
  });

  it("says why a Hindi or code-mixed call has no cue list, and keeps its excerpt", () => {
    render(<EvidenceView evidence={{ ...evidence([]), cues_skipped: true }} />);

    expect(screen.getByTestId("evidence-cues-skipped")).toHaveTextContent(
      "the cues are English words",
    );
    expect(screen.getByText(/Excerpt:/)).toBeInTheDocument();
  });

  it("says nothing about a cue list when the cues were looked for", () => {
    render(<EvidenceView evidence={evidence([])} />);

    expect(screen.queryByTestId("evidence-cues-skipped")).toBeNull();
  });
});
