import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { problemNotice, refusalNotice, textNotice } from "@/lib/api/errors";
import { ConflictLink, NoticeText } from "./conflict-link";

const CONFLICT_ID = "0193b0c4-5f5e-7a8b-9c0d-1e2f3a4b5c6d";

/** The 409 the API answers when a phone and an email name different customers. */
const IDENTITY_CONFLICT = {
  success: false,
  error: {
    code: "identity_conflict",
    title: "Identity conflict",
    detail:
      "The phone and the email belong to different customers; flagged for review, nothing recorded",
    instance: `/api/v1/identity-conflicts/${CONFLICT_ID}`,
  },
};

describe("ConflictLink", () => {
  it("opens the conflict's page, named by its id", () => {
    render(<ConflictLink conflictId="f1" />);

    expect(
      screen.getByRole("link", { name: "identity conflict f1" }),
    ).toHaveAttribute("href", "/review/conflicts/f1");
  });
});

describe("NoticeText", () => {
  it("says the problem and links the conflict a refused submission was recorded as", () => {
    const { container } = render(
      <output>
        <NoticeText notice={refusalNotice(IDENTITY_CONFLICT)} />
      </output>,
    );

    // The same words as the plain-text notice, the conflict now a link.
    expect(container).toHaveTextContent(problemNotice(IDENTITY_CONFLICT));
    expect(
      screen.getByRole("link", { name: `identity conflict ${CONFLICT_ID}` }),
    ).toHaveAttribute("href", `/review/conflicts/${CONFLICT_ID}`);
  });

  it("only says the message when the notice names no conflict", () => {
    const { container } = render(
      <output>
        <NoticeText notice={textNotice("Add a transcript")} />
      </output>,
    );

    expect(container).toHaveTextContent("Add a transcript");
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("says nothing without a notice", () => {
    const { container } = render(
      <output>
        <NoticeText notice={null} />
      </output>,
    );

    expect(container.querySelector("output")).toBeEmptyDOMElement();
  });
});
