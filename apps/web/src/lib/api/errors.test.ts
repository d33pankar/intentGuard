import { describe, expect, it } from "vitest";
import {
  fieldMessages,
  identityConflictId,
  problemCode,
  problemFields,
  problemInstanceId,
  problemMessage,
  problemNotice,
  refusalNotice,
  textNotice,
} from "./errors";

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

describe("problemInstanceId", () => {
  it("reads the id that ends the problem's instance path", () => {
    expect(problemInstanceId(IDENTITY_CONFLICT)).toBe(CONFLICT_ID);
  });

  it("ignores a trailing slash, a query and a fragment", () => {
    for (const instance of [
      `/api/v1/identity-conflicts/${CONFLICT_ID}/`,
      `/api/v1/identity-conflicts/${CONFLICT_ID}?view=full`,
      `https://intentguard.example/api/v1/identity-conflicts/${CONFLICT_ID}#x`,
    ]) {
      expect(problemInstanceId({ error: { code: "x", instance } })).toBe(
        CONFLICT_ID,
      );
    }
  });

  it("is null when the problem names no record", () => {
    expect(problemInstanceId(undefined)).toBeNull();
    expect(problemInstanceId(new Error("boom"))).toBeNull();
    expect(
      problemInstanceId({ errors: [{ message: "Bad email" }] }),
    ).toBeNull();
    expect(
      problemInstanceId({ error: { code: "conflict", instance: null } }),
    ).toBeNull();
    expect(problemInstanceId({ error: { code: "conflict" } })).toBeNull();
    expect(
      problemInstanceId({ error: { code: "conflict", instance: "/" } }),
    ).toBeNull();
    expect(
      problemInstanceId({ error: { code: "conflict", instance: 7 } }),
    ).toBeNull();
  });
});

describe("identityConflictId", () => {
  it("names the conflict a refused submission was recorded as", () => {
    expect(identityConflictId(IDENTITY_CONFLICT)).toBe(CONFLICT_ID);
  });

  it("is null for another problem's instance, or a conflict without one", () => {
    expect(
      identityConflictId({
        error: { code: "conflict", instance: "/api/v1/campaigns/c1" },
      }),
    ).toBeNull();
    expect(
      identityConflictId({
        error: { ...IDENTITY_CONFLICT.error, instance: null },
      }),
    ).toBeNull();
    expect(identityConflictId(undefined)).toBeNull();
  });
});

describe("refusalNotice", () => {
  it("keeps the message and the conflict apart, so a notice can link the conflict", () => {
    expect(refusalNotice(IDENTITY_CONFLICT)).toEqual({
      message: IDENTITY_CONFLICT.error.detail,
      conflictId: CONFLICT_ID,
    });
    expect(
      refusalNotice({ error: { code: "conflict", detail: "Paused" } }),
    ).toEqual({ message: "Paused", conflictId: null });
  });

  it("has a twin for notices that name no record", () => {
    expect(textNotice("Add a transcript")).toEqual({
      message: "Add a transcript",
      conflictId: null,
    });
  });
});

describe("problemNotice", () => {
  it("names the identity conflict a refused submission was recorded as", () => {
    expect(problemNotice(IDENTITY_CONFLICT)).toBe(
      `The phone and the email belong to different customers; flagged for review, nothing recorded (identity conflict ${CONFLICT_ID})`,
    );
  });

  it("is the problem's message for any other refusal, or a conflict without an instance", () => {
    expect(
      problemNotice({
        error: {
          code: "conflict",
          title: "Conflict",
          detail: "The campaign is paused",
          instance: "/api/v1/campaigns/c1",
        },
      }),
    ).toBe("The campaign is paused");
    expect(
      problemNotice({
        error: { ...IDENTITY_CONFLICT.error, instance: null },
      }),
    ).toBe(IDENTITY_CONFLICT.error.detail);
    expect(problemNotice(undefined)).toBe("Something went wrong");
  });
});

describe("problemCode", () => {
  it("reads the envelope problem's code", () => {
    expect(
      problemCode({
        success: false,
        error: { code: "identity_conflict", title: "Identity conflict" },
      }),
    ).toBe("identity_conflict");
  });

  it("is null for anything else", () => {
    expect(problemCode(undefined)).toBeNull();
    expect(problemCode(new Error("boom"))).toBeNull();
    expect(problemCode({ errors: [{ message: "Bad email" }] })).toBeNull();
    expect(problemCode({ error: { title: "No code" } })).toBeNull();
  });
});

describe("problemMessage", () => {
  it("reads the envelope problem", () => {
    expect(
      problemMessage({
        success: false,
        error: { code: "conflict", title: "Conflict", detail: "exists" },
      }),
    ).toBe("exists");
    expect(
      problemMessage({
        success: false,
        error: { code: "forbidden", title: "Forbidden" },
      }),
    ).toBe("Forbidden");
  });

  it("joins allauth errors", () => {
    expect(
      problemMessage({
        status: 400,
        errors: [
          { message: "Bad email", param: "email" },
          { message: "Too short" },
        ],
      }),
    ).toBe("Bad email Too short");
  });

  it("falls back for unknown shapes", () => {
    expect(problemMessage(undefined)).toBe("Something went wrong");
    expect(problemMessage(new Error("boom"))).toBe("boom");
  });
});

describe("fieldMessages", () => {
  it("maps envelope fields and allauth params by field name", () => {
    expect(
      fieldMessages({
        error: { fields: [{ field: "body.email", message: "invalid" }] },
      }),
    ).toEqual({ email: "invalid" });
    expect(
      fieldMessages({ errors: [{ message: "required", param: "password" }] }),
    ).toEqual({ password: "required" });
  });
});

describe("problemFields", () => {
  it("keeps each field's full name, prefix included", () => {
    // A refused dataset cut names its failed checks under `leakage.`.
    expect(
      problemFields({
        error: {
          code: "dataset_leakage",
          fields: [
            {
              field: "leakage.group_in_two_splits",
              message: "2 item(s): k1, k2",
            },
            { field: "selection.sample_size", message: "1 to 5000 items" },
          ],
        },
      }),
    ).toEqual([
      { field: "leakage.group_in_two_splits", message: "2 item(s): k1, k2" },
      { field: "selection.sample_size", message: "1 to 5000 items" },
    ]);
  });

  it("is empty without fields, and skips entries that are not a field and a message", () => {
    expect(problemFields(undefined)).toEqual([]);
    expect(problemFields(new Error("boom"))).toEqual([]);
    expect(problemFields({ error: { code: "x" } })).toEqual([]);
    expect(problemFields({ error: { code: "x", fields: "name" } })).toEqual([]);
    expect(
      problemFields({
        error: {
          code: "x",
          fields: [null, { field: "name" }, { field: 1, message: "m" }],
        },
      }),
    ).toEqual([]);
  });
});
