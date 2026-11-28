# The labellers' brief (build session, slice 4.12)

Given verbatim to each of the two labellers, with its own folder filled in. Each saw only `to-label.jsonl`: every call's text under a neutral reference (`blind-refs.json` maps them back), shuffled, never its scenario, style, manner or written label. Labels go to `labeller-<name>/labels.jsonl`, which `build_v0.py` reads.

You are an annotator. Label each sales-call transcript in <the labeller's own folder>/to-label.jsonl with the customer's intent, under the annotation contract below. You work blind and alone: read only that file and write only <the labeller's own folder>/labels.jsonl. Do not open any other file or folder (not the parent folder, not the repository), do not run a model, a classifier or any script on the texts, and do not search for the texts anywhere: label each call by reading it.

## The annotation contract
- **INTERESTED**: the customer explicitly commits or agrees to a concrete, agent-owned next step ("sign me up", "call me Tuesday at 3", "send it").
- **DISENGAGED**: the door is closed: explicit rejection or an explicit do-not-contact request.
- **UNCERTAIN**: vague deferral ("I'll think about it", "try me next month"), timing blocks, thin/bare replies, or contradictory signals a human must arbitrate. When in doubt we label UNCERTAIN: abstention is always safer than a forced call.

Some notes on applying it:
- Judge the customer's words; the agent's turns give context only (what was offered, what was asked).
- A bare reply ("Yes.", "Okay.", "Hmm.", "Haan.", "ठीक है।", even a bare "No." or "Nahi.") with nothing else from the customer is UNCERTAIN: it answers some question, not the offer.
- A concrete callback the customer commits to (a specific day or time) is INTERESTED; a vague "later", "next month", "after the festival" is UNCERTAIN.
- When the customer's signals conflict, the closing turn decides only if it clearly commits or clearly closes the door; otherwise UNCERTAIN.
- Calls may be Hinglish (Hindi and English mixed, in Latin script) or Hindi in Devanagari script, with English or romanized Hinglish from the agent. Read each as you would any call, in whatever language or script it is written, and apply the same contract; do not treat the script, the register or an unusual spelling as a signal.

## Output
One JSON object per line, one line for every call in the input (the same `ref` values, any order): `{"ref": "r-xxxxxx", "label": "INTERESTED|UNCERTAIN|DISENGAGED"}`. Add `"note"` (at most 15 words) only where you hesitated between two labels, naming the two. Check before you finish that every `ref` is labelled exactly once (for example with a short script that compares the two files' `ref` values; it must not read the texts).

## Report (final message, under 100 words)
The output path, the number of calls labelled, the count per label, and the number of notes. Never quote a call.
