import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { agreementOf } from "@/test/datasets";
import { AgreementCard } from "./agreement-card";

describe("AgreementCard", () => {
  it("shows raw agreement and alpha, each with its n", () => {
    render(<AgreementCard agreement={agreementOf()} />);

    const card = screen.getByTestId("agreement-card");
    expect(card).toHaveTextContent(
      "Over the 2 items read twice, by 2 annotators.",
    );
    expect(screen.getByTestId("agreement-raw-value")).toHaveTextContent("50%");
    expect(screen.getByTestId("agreement-raw-n")).toHaveTextContent("n = 2");
    expect(screen.getByTestId("agreement-alpha-value")).toHaveTextContent(
      "-0.20",
    );
    expect(screen.getByTestId("agreement-alpha-n")).toHaveTextContent("n = 2");
  });

  it("shows Cohen's kappa for each pair, with its n and what it compares", () => {
    render(
      <AgreementCard
        agreement={agreementOf({
          kappa: [
            {
              annotator_a: "u1",
              annotator_a_display: "owner@lab.test",
              annotator_b: "u2",
              annotator_b_display: "reviewer@lab.test",
              value: 0.3333,
              n: 12,
              observed: 0.75,
              expected: 0.625,
            },
            {
              annotator_a: "u1",
              annotator_a_display: "owner@lab.test",
              annotator_b: "u3",
              annotator_b_display: "researcher@lab.test",
              value: null,
              n: 3,
              observed: 1,
              expected: 1,
            },
          ],
        })}
      />,
    );

    const [first, second] = screen.getAllByTestId("kappa-row");
    expect(
      within(first)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    ).toEqual([
      "owner@lab.test · reviewer@lab.test",
      "0.33",
      "12",
      "75%",
      "62.5%",
    ]);
    // Both gave one same label to every item: agreement cannot be told from chance.
    expect(within(second).getByTestId("kappa-value")).toHaveTextContent(
      "not defined",
    );
  });

  it("lays out the confusion: the first reading's label in rows, the second's in columns", () => {
    render(<AgreementCard agreement={agreementOf()} />);

    const table = screen.getByTestId("confusion-table");
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(["First reading", "Interested", "Uncertain", "Disengaged"]);
    expect(
      within(table)
        .getAllByRole("rowheader")
        .map((h) => h.textContent),
    ).toEqual(["Interested", "Uncertain", "Disengaged"]);
    expect(
      screen.getByTestId("confusion-INTERESTED-INTERESTED"),
    ).toHaveTextContent("1");
    expect(
      screen.getByTestId("confusion-INTERESTED-DISENGAGED"),
    ).toHaveTextContent("1");
    expect(
      screen.getByTestId("confusion-DISENGAGED-INTERESTED"),
    ).toHaveTextContent("0");
    expect(screen.getByTestId("confusion-caption")).toHaveTextContent("n = 2");
  });

  it("says every figure is not defined before any item is read twice", () => {
    render(
      <AgreementCard
        agreement={agreementOf({
          items: 0,
          annotators: 1,
          raw: { value: null, n: 0 },
          kappa: [],
          alpha: { value: null, n: 0 },
          confusion: {
            labels: ["INTERESTED", "UNCERTAIN", "DISENGAGED"],
            matrix: [
              [0, 0, 0],
              [0, 0, 0],
              [0, 0, 0],
            ],
            n: 0,
          },
        })}
      />,
    );

    expect(screen.getByTestId("agreement-raw-value")).toHaveTextContent(
      "not defined",
    );
    expect(screen.getByTestId("agreement-raw-n")).toHaveTextContent("n = 0");
    expect(screen.getByTestId("agreement-alpha-value")).toHaveTextContent(
      "not defined",
    );
    expect(screen.getByTestId("kappa-none")).toHaveTextContent(
      "No two annotators have read an item in common yet.",
    );
    expect(screen.getByTestId("confusion-caption")).toHaveTextContent("n = 0");
  });

  it("says alpha is not defined when every reading gives one label, with its n", () => {
    render(
      <AgreementCard
        agreement={agreementOf({
          raw: { value: 1, n: 3 },
          alpha: { value: null, n: 3 },
        })}
      />,
    );

    expect(screen.getByTestId("agreement-raw-value")).toHaveTextContent("100%");
    expect(screen.getByTestId("agreement-alpha-value")).toHaveTextContent(
      "not defined",
    );
    expect(screen.getByTestId("agreement-alpha-n")).toHaveTextContent("n = 3");
  });
});
