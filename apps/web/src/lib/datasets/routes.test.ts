import { describe, expect, it } from "vitest";
import { annotateHref, itemHref, taskHref, versionHref } from "./routes";

describe("routes", () => {
  it("addresses a task, its annotation, its items and versions", () => {
    expect(taskHref("t1")).toBe("/datasets/tasks/t1");
    expect(annotateHref("t1")).toBe("/datasets/tasks/t1/annotate");
    expect(itemHref("t1", "i1")).toBe("/datasets/tasks/t1/items/i1");
    expect(versionHref("v1")).toBe("/datasets/versions/v1");
  });

  it("encodes an id that is not a plain one", () => {
    expect(taskHref("a/b")).toBe("/datasets/tasks/a%2Fb");
  });
});
