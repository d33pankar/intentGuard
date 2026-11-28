import { describe, expect, it } from "vitest";
import { DATASET_NAME_PATTERN, seedSchema } from "./limits";

describe("seedSchema", () => {
  it("takes digits up to 2^31 - 1, and reads an empty seed as 0", () => {
    expect(seedSchema.parse("42")).toBe(42);
    expect(seedSchema.parse(" ")).toBe(0);
    expect(seedSchema.parse("2147483647")).toBe(2147483647);
    for (const seed of ["-1", "1.5", "2147483648", "seven"]) {
      expect(seedSchema.safeParse(seed).success).toBe(false);
    }
  });
});

describe("DATASET_NAME_PATTERN", () => {
  it("takes lowercase words joined by hyphens, as the API names datasets", () => {
    expect(DATASET_NAME_PATTERN.test("intent-calls-v2")).toBe(true);
    for (const name of ["Intent", "intent_calls", "-calls", "calls-", "a--b"]) {
      expect(DATASET_NAME_PATTERN.test(name)).toBe(false);
    }
  });
});
