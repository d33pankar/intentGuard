import type { Evidence } from "@intentguard/api-client";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { llmEvidence } from "@/test/llm";
import { EvidenceView } from "./evidence-view";
import { LlmEvidenceView } from "./llm-evidence";

function evidence(fields: Partial<Evidence> = {}): Evidence {
  return {
    schema_version: 3,
    verdict: "LLM answered INTERESTED (grounded).",
    guard: null,
    prompt: [],
    cues: [],
    excerpt: "Customer: Yes please, send me the details.",
    llm: llmEvidence(),
    ...fields,
  };
}

describe("LlmEvidenceView", () => {
  it("shows which provider and model answered, the rationale and its quotes, grounded", () => {
    render(<LlmEvidenceView llm={llmEvidence()} />);
    const view = screen.getByTestId("llm-evidence");

    expect(view).toHaveAttribute("data-grounded", "true");
    expect(screen.getByTestId("llm-answered-by")).toHaveTextContent(
      "OpenAI-compatible · stub-model",
    );
    expect(view).toHaveTextContent("prompt wts-llm-1");
    expect(screen.getByTestId("llm-grounded")).toHaveTextContent("Grounded");
    expect(screen.getByTestId("llm-rationale")).toHaveTextContent(
      "The stub read the customer as interested.",
    );
    expect(
      within(screen.getByTestId("llm-quotes")).getAllByRole("listitem")[0],
    ).toHaveTextContent("“Yes please, send me the details.”");
    expect(screen.queryByTestId("llm-not-grounded")).not.toBeInTheDocument();
    expect(screen.getByTestId("llm-own-label")).toHaveTextContent(
      "Its own label: Interested (interested 0.80, uncertain 0.15, disengaged 0.05).",
    );
  });

  it("says not grounded when no quote occurs in the text sent, and counts the dropped ones", () => {
    render(
      <LlmEvidenceView
        llm={llmEvidence({
          grounded: false,
          quote_count: 0,
          dropped_quotes: 2,
          quotes: [],
        })}
      />,
    );

    expect(screen.getByTestId("llm-evidence")).toHaveAttribute(
      "data-grounded",
      "false",
    );
    expect(screen.getByTestId("llm-grounded")).toHaveTextContent(
      "Not grounded",
    );
    expect(screen.getByTestId("llm-not-grounded")).toHaveTextContent(
      "no quote the model gave occurs word for word in the text it was sent",
    );
    expect(screen.getByTestId("llm-dropped")).toHaveTextContent(
      "2 quotes the model gave do not occur in the text sent, word for word: they were dropped.",
    );
    expect(screen.queryByTestId("llm-quotes")).not.toBeInTheDocument();
    // The rationale still shows, flagged.
    expect(screen.getByTestId("llm-rationale")).toBeInTheDocument();
  });

  it("renders the rationale and the quotes as plain text, never as HTML, markdown or links", () => {
    const hostile =
      '<img src=x onerror="alert(1)"><a href="https://evil.example">here</a>';
    const markdown = "**Stop calling** [them](https://evil.example)";
    const { container } = render(
      <LlmEvidenceView
        llm={llmEvidence({ rationale: hostile, quotes: [markdown, hostile] })}
      />,
    );

    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(container.querySelector("strong")).toBeNull();
    expect(screen.getByTestId("llm-rationale").textContent).toBe(hostile);
    const quotes = within(screen.getByTestId("llm-quotes")).getAllByRole(
      "listitem",
    );
    expect(quotes.map((q) => q.textContent)).toEqual([
      `“${markdown}”`,
      `“${hostile}”`,
    ]);
  });

  it("keeps two equal quotes apart", () => {
    render(
      <LlmEvidenceView
        llm={llmEvidence({ quotes: ["Same words.", "Same words."] })}
      />,
    );
    expect(
      within(screen.getByTestId("llm-quotes")).getAllByRole("listitem"),
    ).toHaveLength(2);
  });

  it("says quietly when the probabilities were rescaled, and nothing otherwise", () => {
    const { rerender } = render(
      <LlmEvidenceView llm={llmEvidence({ renormalised: true })} />,
    );
    expect(screen.getByTestId("llm-renormalised")).toHaveTextContent(
      "Its probabilities summed to almost 1 and were rescaled to sum to 1.",
    );
    expect(screen.getByTestId("llm-renormalised")).toHaveClass("text-xs");

    rerender(<LlmEvidenceView llm={llmEvidence()} />);
    expect(screen.queryByTestId("llm-renormalised")).toBeNull();
  });

  it("says when the text sent was cut", () => {
    render(<LlmEvidenceView llm={llmEvidence({ truncated: true })} />);
    expect(screen.getByTestId("llm-truncated")).toHaveTextContent(
      "The text sent was cut at 12,000 characters: the model read only its start.",
    );
  });

  it("says why the rationale and the quotes are gone once retention removed them", () => {
    render(
      <LlmEvidenceView
        llm={llmEvidence({ rationale: "", quotes: [] })}
        redacted
      />,
    );
    expect(screen.getByTestId("llm-redacted")).toHaveTextContent(
      "Rationale and quotes removed by retention.",
    );
    expect(screen.queryByTestId("llm-rationale")).not.toBeInTheDocument();
    expect(screen.getByTestId("llm-grounded")).toHaveTextContent("Grounded");
  });
});

describe("the evidence card of an LLM assessment", () => {
  it("adds the LLM's answer to the verdict, and nothing for any other model", () => {
    const { rerender } = render(<EvidenceView evidence={evidence()} />);
    expect(screen.getByTestId("evidence")).toHaveTextContent(
      "LLM answered INTERESTED (grounded).",
    );
    expect(screen.getByTestId("llm-rationale")).toBeInTheDocument();

    rerender(
      <EvidenceView evidence={evidence({ llm: null, schema_version: 2 })} />,
    );
    expect(screen.queryByTestId("llm-evidence")).not.toBeInTheDocument();
  });

  it("passes retention's redaction on", () => {
    render(
      <EvidenceView
        evidence={evidence({
          redacted: true,
          excerpt: "",
          llm: llmEvidence({ rationale: "", quotes: [] }),
        })}
      />,
    );
    expect(screen.getByTestId("llm-redacted")).toBeInTheDocument();
  });
});
