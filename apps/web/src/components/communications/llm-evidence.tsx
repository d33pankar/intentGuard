import type { LlmEvidence } from "@intentguard/api-client";
import { Badge } from "@/components/ui/badge";
import { providerLabel } from "@/lib/llm";
import { labelName } from "@/lib/shadow";

/** The prompt's cut: the evidence says when the text sent was longer (ADR-0036). */
export const LLM_TEXT_LIMIT = 12_000;

const PROBABILITY = new Intl.NumberFormat("en", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

/** Each quote with a key of its own: a quote that repeats is keyed by its occurrence. */
function keyedQuotes(
  quotes: readonly string[],
): { key: string; quote: string }[] {
  const seen = new Map<string, number>();
  return quotes.map((quote) => {
    const occurrence = (seen.get(quote) ?? 0) + 1;
    seen.set(quote, occurrence);
    return { key: `${occurrence}:${quote}`, quote };
  });
}

function quotesDroppedText(count: number): string {
  return count === 1
    ? "1 quote the model gave does not occur in the text sent, word for word: it was dropped."
    : `${count} quotes the model gave do not occur in the text sent, word for word: they were dropped.`;
}

/**
 * What an LLM scorer answered (evidence schema 3, ADR-0036): which provider
 * and model answered with which prompt, whether its rationale is grounded
 * (a quote of it occurs word for word in the text sent), the rationale and
 * the quotes it kept, its own label and probabilities (kept for comparison:
 * the band made the label; rescaled when they summed to almost 1), and
 * whether the text sent was cut.
 *
 * The rationale and the quotes are a model's output, steered by whatever
 * the customer said: untrusted text. They are rendered as plain text only,
 * never as HTML, markdown or links. Once retention has removed the text
 * (`redacted`), they are gone and one line says why.
 */
export function LlmEvidenceView({
  llm,
  redacted = false,
}: {
  llm: LlmEvidence;
  redacted?: boolean;
}) {
  const quotes = llm.quotes ?? [];
  const rationale = llm.rationale ?? "";
  return (
    <div
      className="space-y-2 rounded-md border p-3 text-sm"
      data-testid="llm-evidence"
      data-grounded={llm.grounded ? "true" : "false"}
    >
      <p className="flex flex-wrap items-center gap-2">
        <span className="font-medium" data-testid="llm-answered-by">
          {providerLabel(llm.provider)} · {llm.provider_model}
        </span>
        <span className="text-xs text-muted-foreground">
          prompt {llm.prompt_version}
        </span>
        <Badge
          variant={llm.grounded ? "secondary" : "outline"}
          data-testid="llm-grounded"
        >
          {llm.grounded ? "Grounded" : "Not grounded"}
        </Badge>
      </p>
      {redacted ? (
        <p className="text-xs text-muted-foreground" data-testid="llm-redacted">
          Rationale and quotes removed by retention.
        </p>
      ) : (
        <>
          {rationale ? (
            <div>
              <p className="text-xs uppercase tracking-wide text-muted-foreground">
                The model&apos;s rationale
              </p>
              <p
                className="whitespace-pre-wrap break-words"
                data-testid="llm-rationale"
              >
                {rationale}
              </p>
            </div>
          ) : null}
          {quotes.length > 0 ? (
            <ul className="space-y-1" data-testid="llm-quotes">
              {keyedQuotes(quotes).map(({ key, quote }) => (
                <li
                  key={key}
                  className="whitespace-pre-wrap break-words border-l-2 pl-2 italic"
                >
                  “{quote}”
                </li>
              ))}
            </ul>
          ) : null}
          {!llm.grounded ? (
            <p
              className="text-xs text-muted-foreground"
              data-testid="llm-not-grounded"
            >
              Not grounded: no quote the model gave occurs word for word in the
              text it was sent, so nothing ties the rationale to what the
              customer said.
            </p>
          ) : null}
        </>
      )}
      {llm.dropped_quotes > 0 ? (
        <p className="text-xs text-muted-foreground" data-testid="llm-dropped">
          {quotesDroppedText(llm.dropped_quotes)}
        </p>
      ) : null}
      {llm.truncated ? (
        <p
          className="text-xs text-muted-foreground"
          data-testid="llm-truncated"
        >
          The text sent was cut at {LLM_TEXT_LIMIT.toLocaleString("en")}{" "}
          characters: the model read only its start.
        </p>
      ) : null}
      <p className="text-xs text-muted-foreground" data-testid="llm-own-label">
        Its own label: {labelName(llm.label)} (interested{" "}
        {PROBABILITY.format(llm.p_interested)}, uncertain{" "}
        {PROBABILITY.format(llm.p_uncertain)}, disengaged{" "}
        {PROBABILITY.format(llm.p_disengaged)}). The score comes from the
        probabilities; the campaign&apos;s band makes the label.
      </p>
      {llm.renormalised ? (
        <p
          className="text-xs text-muted-foreground"
          data-testid="llm-renormalised"
        >
          Its probabilities summed to almost 1 and were rescaled to sum to 1.
        </p>
      ) : null}
    </div>
  );
}
