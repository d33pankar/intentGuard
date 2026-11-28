import { describe, expect, it } from "vitest";
import { progressOf } from "@/test/datasets";
import {
  formatCoefficient,
  formatShare,
  NOT_DEFINED,
  readTwice,
  readTwicePercent,
} from "./figures";

describe("figures", () => {
  it("writes a share as a percentage, and null as not defined", () => {
    expect(formatShare(0.5)).toBe("50%");
    expect(formatShare(2 / 3)).toBe("66.7%");
    expect(formatShare(null)).toBe(NOT_DEFINED);
  });

  it("writes a coefficient to two places, and null as not defined", () => {
    expect(formatCoefficient(0.33333)).toBe("0.33");
    expect(formatCoefficient(-0.2)).toBe("-0.20");
    expect(formatCoefficient(-0.001)).toBe("0.00");
    expect(formatCoefficient(null)).toBe("not defined");
  });

  it("counts the items read twice: agreed, disputed and adjudicated", () => {
    const progress = progressOf({
      open: 3,
      agreed: 2,
      disputed: 1,
      adjudicated: 1,
      unavailable: 1,
    });
    expect(readTwice(progress)).toBe(4);
    expect(readTwicePercent(progress)).toBe(50);
    // Rounded down, never 100% before the last item.
    expect(readTwicePercent(progressOf({ open: 1, agreed: 199 }))).toBe(99);
    expect(readTwicePercent(progressOf())).toBe(0);
  });
});
