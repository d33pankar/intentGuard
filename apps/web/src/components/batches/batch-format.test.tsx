import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BATCH_COLUMNS } from "@/lib/batches";
import { BatchFormat } from "./batch-format";

describe("BatchFormat", () => {
  it("lists the columns of format v1 and explains the three kinds of file", () => {
    render(<BatchFormat />);
    const format = screen.getByTestId("batch-format");

    expect(format).toHaveTextContent(BATCH_COLUMNS.join(","));
    for (const kind of [".csv", ".jsonl", ".zip", ".txt", ".eml"]) {
      expect(format).toHaveTextContent(kind);
    }
    // A zip's transcripts are read from their header block.
    expect(format).toHaveTextContent("Customer Name:");
    expect(format).toHaveTextContent("10,000 records and 50 MiB");
  });

  it("downloads a CSV template that holds the header alone", () => {
    render(<BatchFormat />);
    const template = screen.getByRole("link", {
      name: "Download CSV template",
    });

    expect(template).toHaveAttribute("download", "communications-template.csv");
    const [scheme, body] = (template.getAttribute("href") ?? "").split(",", 2);
    expect(scheme).toBe("data:text/csv;charset=utf-8");
    expect(decodeURIComponent(body)).toBe(`${BATCH_COLUMNS.join(",")}\n`);
  });
});
