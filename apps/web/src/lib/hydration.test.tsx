import { render, screen } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { useHydrated } from "./hydration";

function Probe() {
  return <span>{useHydrated() ? "browser" : "server"}</span>;
}

describe("useHydrated", () => {
  it("is false on the server", () => {
    expect(renderToString(<Probe />)).toContain("server");
  });

  it("is true in the browser", () => {
    render(<Probe />);

    expect(screen.getByText("browser")).toBeInTheDocument();
  });
});
