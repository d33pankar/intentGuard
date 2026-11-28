import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { annotatedText } from "@/test/datasets";
import { AnnotationTextCard } from "./annotation-text-card";

const TEXT = annotatedText();

describe("AnnotationTextCard", () => {
  it("shows the text with its place in the task, its channel and its day", () => {
    render(<AnnotationTextCard communication={TEXT} position={3} total={40} />);

    const card = screen.getByTestId("annotation-text-card");
    expect(screen.getByTestId("annotation-position")).toHaveTextContent(
      "Item 3 of 40",
    );
    expect(screen.getByTestId("annotation-text")).toHaveTextContent(
      "Customer: Maybe after the festival.",
    );
    // A communication dated without a time is stored at midnight UTC: its day, read in UTC.
    expect(card).toHaveTextContent(
      `Call · ${new Date("2026-11-20T00:00:00Z").toLocaleDateString(undefined, { timeZone: "UTC" })}`,
    );
    expect(card).toHaveTextContent(`${TEXT.text?.length} characters`);
  });

  it("links nowhere: the communication's page would show the model's reading", () => {
    render(<AnnotationTextCard communication={TEXT} position={1} />);

    expect(
      within(screen.getByTestId("annotation-text-card")).queryByRole("link"),
    ).toBeNull();
    expect(screen.getByTestId("annotation-position")).toHaveTextContent(
      /^Item 1$/,
    );
  });

  it("says when identifiers were masked on receipt", () => {
    render(
      <AnnotationTextCard
        communication={{ ...TEXT, masked: true, text: "Call me on [phone]." }}
        position={1}
      />,
    );

    expect(screen.getByTestId("transcript-masked")).toHaveTextContent(
      "Identifiers masked",
    );
    expect(
      screen.getByText(/replaced with \[phone\] and \[email\]/),
    ).toBeVisible();
  });

  it("says retention removed a purged text", () => {
    render(
      <AnnotationTextCard
        communication={{ ...TEXT, has_text: false, text: null }}
        position={1}
      />,
    );

    expect(screen.getByTestId("transcript-purged")).toHaveTextContent(
      "Text removed by retention.",
    );
    expect(screen.queryByTestId("annotation-text")).toBeNull();
  });
});
