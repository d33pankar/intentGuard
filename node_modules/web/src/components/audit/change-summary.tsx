import { fieldChanges, formatChangeValue } from "@/lib/audit";

function Value({ value }: { value: unknown }) {
  const text = formatChangeValue(value);
  return (
    <span className="inline-block max-w-48 truncate align-bottom" title={text}>
      {text}
    </span>
  );
}

/**
 * What an audit event changed, one field per line: "field: before → after",
 * or "field changed" for personal data, whose values the trail never holds.
 */
export function ChangeSummary({
  changes,
}: {
  changes: Readonly<Record<string, unknown>>;
}) {
  const fields = fieldChanges(changes);
  if (fields.length === 0) {
    return <span className="text-muted-foreground">—</span>;
  }
  return (
    <ul className="space-y-0.5" data-testid="change-summary">
      {fields.map((change) => (
        <li key={change.field}>
          <span className="font-mono text-xs">{change.field}</span>
          {change.kind === "changed" ? (
            <span className="text-muted-foreground"> changed</span>
          ) : (
            <>
              {": "}
              <Value value={change.before} />
              {" → "}
              <Value value={change.after} />
            </>
          )}
        </li>
      ))}
    </ul>
  );
}
