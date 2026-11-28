import { describe, expect, it } from "vitest";
import { isTypingTarget, labelForKey } from "./keyboard";

describe("labelForKey", () => {
  it("picks the labels in order with the keys 1 to 3", () => {
    expect(labelForKey("1")).toBe("INTERESTED");
    expect(labelForKey("2")).toBe("UNCERTAIN");
    expect(labelForKey("3")).toBe("DISENGAGED");
  });

  it.each(["0", "4", "a", "Enter", "11", ""])("ignores %j", (key) => {
    expect(labelForKey(key)).toBeNull();
  });
});

describe("isTypingTarget", () => {
  it.each([
    ["a text field", () => document.createElement("input")],
    ["a text area", () => document.createElement("textarea")],
    ["a select", () => document.createElement("select")],
    [
      "a date field",
      () => Object.assign(document.createElement("input"), { type: "date" }),
    ],
  ])("is typing in %s", (_, element) => {
    expect(isTypingTarget(element())).toBe(true);
  });

  it("is typing in editable content", () => {
    const div = document.createElement("div");
    Object.defineProperty(div, "isContentEditable", { value: true });
    expect(isTypingTarget(div)).toBe(true);
  });

  it.each([
    ["a button", () => document.createElement("button")],
    [
      "a radio button",
      () => Object.assign(document.createElement("input"), { type: "radio" }),
    ],
    ["the page", () => document.body],
  ])("is not typing on %s", (_, element) => {
    expect(isTypingTarget(element())).toBe(false);
  });

  it("is not typing without an element", () => {
    expect(isTypingTarget(null)).toBe(false);
    expect(isTypingTarget(window)).toBe(false);
  });
});
