import { describe, expect, it } from "vitest";
import {
  annotationLabelName,
  itemStateLabel,
  NOT_SET,
  scenarioName,
  styleName,
  taskStatusLabel,
} from "./vocabulary";

describe("vocabulary", () => {
  it("names labels, scenarios, styles, states and statuses", () => {
    expect(annotationLabelName("DISENGAGED")).toBe("Disengaged");
    expect(scenarioName("polite_deflection")).toBe("Polite deflection");
    expect(scenarioName("opt_out")).toBe("Opt-out");
    expect(styleName("hinglish_devanagari")).toBe("Hinglish, Devanagari");
    expect(itemStateLabel("disputed")).toBe("Disputed");
    expect(taskStatusLabel("closed")).toBe("Closed");
  });

  it("says a blank scenario or style is not set", () => {
    expect(scenarioName("")).toBe(NOT_SET);
    expect(styleName("")).toBe(NOT_SET);
  });

  it("renders what the API adds first, never an inherited property", () => {
    expect(annotationLabelName("NEW_LABEL")).toBe("NEW_LABEL");
    expect(scenarioName("brand_new")).toBe("Brand New");
    expect(itemStateLabel("on_hold")).toBe("On Hold");
    expect(taskStatusLabel("archived")).toBe("Archived");
    expect(taskStatusLabel("constructor")).toBe("Constructor");
    expect(annotationLabelName("toString")).toBe("toString");
  });
});
