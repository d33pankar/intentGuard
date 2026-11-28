/** Shown to a member whose role does not manage research. */
export function ExperimentsDenied() {
  return (
    <p
      className="text-sm text-muted-foreground"
      data-testid="experiments-denied"
    >
      Owners, admins and researchers read the experiment runs.
    </p>
  );
}
