import { cn } from "cn";
import type { Ref } from "react";

/*
 * The write-only secret of an LLM provider credential (ADR-0036).
 *
 * A plain, uncontrolled `<input>`: the text lives in the DOM alone, never in
 * React state (the shared `Input` is Base UI's field control, whose
 * validation keeps the value in state) and never in the form library's. The
 * form reads it once, at submit, and empties the field at once
 * (`takeSecret`).
 *
 * - It has no `name`, so a native submission (before hydration) never
 *   carries it into a URL or a request.
 * - It is a text input, not a password one: a browser's password manager
 *   would save a provider's key as this site's password and fill it into the
 *   sign-in form. Autocomplete, spelling (which may send text to a remote
 *   service), correction and capitalization are off, and password managers'
 *   own opt-outs are set; the characters are masked where the browser
 *   supports `-webkit-text-security`.
 */

const INPUT =
  "h-8 w-full min-w-0 rounded-lg border border-input bg-transparent px-2.5 py-1 font-mono text-base transition-colors outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:cursor-not-allowed disabled:bg-input/50 disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-3 aria-invalid:ring-destructive/20 md:text-sm [-webkit-text-security:disc]";

interface SecretInputProps {
  id: string;
  inputRef: Ref<HTMLInputElement>;
  disabled?: boolean;
  invalid?: boolean;
  describedBy?: string;
}

export function SecretInput({
  id,
  inputRef,
  disabled,
  invalid,
  describedBy,
}: SecretInputProps) {
  return (
    <input
      ref={inputRef}
      id={id}
      type="text"
      autoComplete="off"
      autoCorrect="off"
      autoCapitalize="off"
      spellCheck={false}
      data-1p-ignore=""
      data-lpignore="true"
      data-bwignore=""
      data-form-type="other"
      data-testid="llm-secret-input"
      className={cn(INPUT)}
      disabled={disabled}
      aria-invalid={invalid ? true : undefined}
      aria-describedby={describedBy}
    />
  );
}

/** The secret the field holds, read once: the field is emptied before it is returned. */
export function takeSecret(input: HTMLInputElement | null): string {
  if (!input) {
    return "";
  }
  const secret = input.value;
  input.value = "";
  return secret;
}
