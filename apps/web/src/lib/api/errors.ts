/** Turn an API failure (envelope problem or allauth error list) into messages. */

type Problem = {
  code?: string;
  title?: string;
  detail?: string | null;
  fields?: { field: string; message: string }[];
  instance?: string | null;
};
type Envelope = { success?: boolean; error?: Problem | null };
type AllauthError = { message: string; code?: string; param?: string };
type AllauthErrorResponse = { status?: number; errors?: AllauthError[] };

export type FieldMessages = Record<string, string>;

/** The envelope problem's machine-readable code (e.g. `identity_conflict`), or null. */
export function problemCode(error: unknown): string | null {
  if (!error || typeof error !== "object") {
    return null;
  }
  const code = (error as Envelope).error?.code;
  return typeof code === "string" ? code : null;
}

/**
 * The id that ends the problem's `instance` (RFC 9457), the path of the record
 * the problem is about: on a 409 `identity_conflict`, the conflict the refused
 * submission was recorded as (`/api/v1/identity-conflicts/<id>`). Null when
 * the problem names no record.
 */
export function problemInstanceId(error: unknown): string | null {
  if (!error || typeof error !== "object") {
    return null;
  }
  const instance = (error as Envelope).error?.instance;
  if (typeof instance !== "string") {
    return null;
  }
  const [path] = instance.split(/[?#]/, 1);
  return path.split("/").findLast((segment) => segment !== "") ?? null;
}

/**
 * The identity conflict a refused submission was recorded as (ADR-0022): on
 * a 409 `identity_conflict`, the id that ends the problem's `instance`. Null
 * for any other problem, or a conflict that names no record.
 */
export function identityConflictId(error: unknown): string | null {
  return problemCode(error) === "identity_conflict"
    ? problemInstanceId(error)
    : null;
}

/**
 * A form's notice as data: what it says, and the identity conflict a refused
 * submission was recorded as, which the notice links to (`ProblemNotice`).
 */
export interface Notice {
  message: string;
  conflictId: string | null;
}

/** A notice that only says something: it names no record. */
export function textNotice(message: string): Notice {
  return { message, conflictId: null };
}

/** A refused submission's notice: the problem's message, and the conflict it was recorded as. */
export function refusalNotice(error: unknown): Notice {
  return {
    message: problemMessage(error),
    conflictId: identityConflictId(error),
  };
}

/**
 * A refused submission's message as plain text: the problem's, and for an
 * identity conflict the id it was recorded under, so the record a reviewer
 * will decide can be named.
 */
export function problemNotice(error: unknown): string {
  const { message, conflictId } = refusalNotice(error);
  return conflictId ? `${message} (identity conflict ${conflictId})` : message;
}

export function problemMessage(
  error: unknown,
  fallback = "Something went wrong",
): string {
  if (!error || typeof error !== "object") {
    return fallback;
  }
  const envelope = error as Envelope;
  if (envelope.error) {
    return envelope.error.detail || envelope.error.title || fallback;
  }
  const allauth = error as AllauthErrorResponse;
  if (Array.isArray(allauth.errors) && allauth.errors.length > 0) {
    return allauth.errors.map((e) => e.message).join(" ");
  }
  if (
    "message" in error &&
    typeof (error as { message: unknown }).message === "string"
  ) {
    return (error as { message: string }).message;
  }
  return fallback;
}

/**
 * The problem's fields as the API names them, prefixes kept
 * (`selection.sample_size`, `leakage.group_in_two_splits`): `fieldMessages`
 * keeps only the last part, which is what a form's fields are called.
 */
export function problemFields(
  error: unknown,
): { field: string; message: string }[] {
  if (!error || typeof error !== "object") {
    return [];
  }
  const fields: unknown = (error as Envelope).error?.fields;
  if (!Array.isArray(fields)) {
    return [];
  }
  return fields.flatMap((entry: unknown) => {
    if (!entry || typeof entry !== "object") {
      return [];
    }
    const { field, message } = entry as Record<string, unknown>;
    return typeof field === "string" && typeof message === "string"
      ? [{ field, message }]
      : [];
  });
}

export function fieldMessages(error: unknown): FieldMessages {
  const out: FieldMessages = {};
  if (!error || typeof error !== "object") {
    return out;
  }
  const envelope = error as Envelope;
  for (const f of envelope.error?.fields ?? []) {
    out[f.field.split(".").pop() ?? f.field] = f.message;
  }
  const allauth = error as AllauthErrorResponse;
  for (const e of allauth.errors ?? []) {
    if (e.param) {
      out[e.param] = e.message;
    }
  }
  return out;
}
