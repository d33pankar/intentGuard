import type { ReactNode } from "react";
import { problemCode, problemMessage } from "@/lib/api/errors";
import { leakageCheckName, leakageRefusals } from "@/lib/datasets/leakage";

/** A sentence from the API's words: they end without a full stop. */
function sentence(text: string): string {
  return /[.!?]$/.test(text) ? text : `${text}.`;
}

/** A refusal the dialog explains: what happened, then the details. */
function Explained({
  code,
  title,
  children,
}: {
  code: string;
  title: string;
  children: ReactNode;
}) {
  return (
    <div
      role="alert"
      className="space-y-2 rounded-md border border-destructive/30 px-3 py-2 text-sm"
      data-testid="version-problem"
      data-code={code}
    >
      <p className="font-medium text-destructive">{title}</p>
      {children}
    </div>
  );
}

/**
 * Why the API refused to cut a version (ADR-0029), or would refuse it
 * (`previewed`: the refusal a dry run met, ADR-0031). A failed leakage
 * check (422 `dataset_leakage`) names the checks and the keys of the items
 * that fail them, communication ids, never a text; an empty cut (422
 * `dataset_empty`) says how many examples were left out, and why an
 * example may enter at all; a cut too large (422 `dataset_too_large`) says
 * how to narrow it; a split left empty (422 `dataset_split_empty`) and too
 * many stranded items (422 `dataset_stranded`) say what to choose instead.
 * Anything else, as the API words it.
 */
export function VersionProblem({
  error,
  previewed = false,
}: {
  error: unknown;
  previewed?: boolean;
}) {
  const code = problemCode(error);
  const outcome = previewed ? "so it would not be cut" : "so nothing was cut";
  if (code === "dataset_leakage") {
    const findings = leakageRefusals(error);
    return (
      <Explained
        code={code}
        title={`The version fails a leakage check, ${outcome}.`}
      >
        {findings.length > 0 ? (
          <>
            <p className="text-muted-foreground">
              Each check names the items that fail it by key, a
              communication&apos;s id:
            </p>
            <ul className="space-y-1" data-testid="leakage-findings">
              {findings.map((finding) => (
                <li key={finding.check}>
                  <span className="font-medium">
                    {leakageCheckName(finding.check)}
                  </span>
                  :{" "}
                  <span className="break-all font-mono text-xs">
                    {finding.detail}
                  </span>
                </li>
              ))}
            </ul>
          </>
        ) : (
          <p>{problemMessage(error)}</p>
        )}
      </Explained>
    );
  }
  if (code === "dataset_empty") {
    return (
      <Explained code={code} title="No labelled example can enter the version.">
        <p>{sentence(problemMessage(error))}</p>
        <p className="text-muted-foreground">
          An example enters only if the organization had training consent when
          it was labelled, or its communication was received as synthetic data
          (Settings → Organization), and only while its text is still stored as
          it was labelled.
        </p>
      </Explained>
    );
  }
  if (code === "dataset_split_empty") {
    return (
      <Explained
        code={code}
        title={`A split of the version would hold no item, ${outcome}.`}
      >
        <p>{sentence(problemMessage(error))}</p>
        <p className="text-muted-foreground">
          A version holds items in train, val and test: one without a test split
          measures nothing. Texts another of the organization&apos;s datasets
          trains or validates on stay out of test, and stranded items enter no
          split. Add tasks with other communications, or a period of review
          examples.
        </p>
      </Explained>
    );
  }
  if (code === "dataset_stranded") {
    return (
      <Explained
        code={code}
        title={`Too many items would be stranded by registered test splits, ${outcome}.`}
      >
        <p>{sentence(problemMessage(error))}</p>
        <p className="text-muted-foreground">
          A stranded item&apos;s text is in a registered test split while an
          earlier version trained or validated on it, so it can enter no split.
          With more than a quarter of its items stranded, the version would no
          longer stand for the tasks it was cut from: choose tasks without them
          (the preview lists their keys).
        </p>
      </Explained>
    );
  }
  if (code === "dataset_too_large") {
    return (
      <Explained code={code} title="The version would be too large to cut.">
        <p>{sentence(problemMessage(error))}</p>
        <p className="text-muted-foreground">
          Choose fewer tasks or a shorter period of review examples.
        </p>
      </Explained>
    );
  }
  return (
    <p
      role="alert"
      className="text-sm text-destructive"
      data-testid="version-problem"
      data-code={code ?? undefined}
    >
      {problemMessage(error)}
    </p>
  );
}
