import type { CueHit, Evidence } from "@intentguard/api-client";
import { LlmEvidenceView } from "@/components/communications/llm-evidence";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const GUARD_LABELS: Record<string, string> = {
  opt_out: "Explicit opt-out rule",
  bare_reply: "Bare reply: abstained",
};

interface QuoteCard {
  key: string;
  speaker: string;
  quote: string;
  cues: string[];
}

/** One card per speaker and quote, naming every cue found in it, in first-seen order. */
function groupByQuote(hits: readonly CueHit[]): QuoteCard[] {
  const keyOf = (hit: CueHit) => JSON.stringify([hit.speaker ?? "", hit.quote]);
  const keys = [...new Set(hits.map(keyOf))]; // a Set keeps first-seen order
  return keys.map((key) => {
    const group = hits.filter((hit) => keyOf(hit) === key);
    return {
      key,
      speaker: group[0].speaker ?? "",
      quote: group[0].quote,
      cues: group.map((hit) => hit.cue),
    };
  });
}

function cueLabel(cues: readonly string[]): string {
  const quoted = cues.map((cue) => `“${cue}”`).join(", ");
  return cues.length === 1 ? `cue ${quoted}` : `cues ${quoted}`;
}

/**
 * The grounds of a verdict: each strong cue with who said it and the sentence
 * it was found in, the weak mentions, and, without strong cues, an excerpt.
 * Once retention has removed the text (`redacted`), the quotes and the
 * excerpt are gone: the cues are named without them, and one line says why.
 * An LLM scorer's answer (schema 3) adds its rationale and quotes, as plain
 * text (`LlmEvidenceView`).
 */
export function EvidenceView({ evidence }: { evidence: Evidence }) {
  const cues = evidence.cues ?? [];
  const prompt = evidence.prompt ?? [];
  const redacted = evidence.redacted === true;
  const cards = groupByQuote(cues.filter((c) => c.strong));
  const weak = cues.filter((c) => !c.strong).map((c) => c.cue);
  return (
    <div className="space-y-4 text-sm" data-testid="evidence">
      <p className="font-medium">
        {evidence.verdict}
        {evidence.guard ? (
          <Badge variant="outline" className="ml-2">
            {GUARD_LABELS[evidence.guard] ?? evidence.guard}
          </Badge>
        ) : null}
      </p>
      {cards.length > 0 ? (
        <ul className="space-y-2">
          {cards.map((card) => (
            <li key={card.key} className="rounded-md border bg-muted/40 p-3">
              <p
                className={cn(
                  "text-xs uppercase tracking-wide text-muted-foreground",
                  !redacted && "mb-1",
                )}
              >
                {card.speaker ? `${card.speaker} said` : "Found"} ·{" "}
                {cueLabel(card.cues)}
              </p>
              {redacted ? null : <p className="italic">“{card.quote}”</p>}
            </li>
          ))}
        </ul>
      ) : null}
      {evidence.llm ? (
        <LlmEvidenceView llm={evidence.llm} redacted={redacted} />
      ) : null}
      {weak.length > 0 ? (
        <p className="text-xs text-muted-foreground">
          Weak mentions (not intent evidence): {weak.join(", ")}
        </p>
      ) : null}
      {evidence.cues_skipped === true ? (
        <p
          className="text-xs text-muted-foreground"
          data-testid="evidence-cues-skipped"
        >
          No cue list: the cues are English words, and this call is in Hindi or
          mixes Hindi and English. The verdict is the model&apos;s alone.
        </p>
      ) : null}
      {redacted ? (
        <p
          className="text-xs text-muted-foreground"
          data-testid="evidence-redacted"
        >
          Quotes removed by retention.
        </p>
      ) : null}
      {!redacted && cards.length === 0 && evidence.excerpt ? (
        <p className="text-muted-foreground">
          <span className="font-medium text-foreground">Excerpt: </span>
          {evidence.excerpt}
        </p>
      ) : null}
      {prompt.length > 0 ? (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer">
            Hypotheses given to the model
          </summary>
          <ul className="mt-1 list-disc pl-5">
            {prompt.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}
