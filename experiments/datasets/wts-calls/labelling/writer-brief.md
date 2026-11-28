# The writers' brief (build session, slice 4.3)

Given verbatim to the two writers, with their folder and share filled in.

You are writing synthetic sales-call transcripts for `wts-calls` version 0, a provisional research dataset of IntentGuard v2 (a system that reads what a customer says on an outbound sales call and decides whether a campaign should keep contacting them). Every call you write will be labelled blind by two independent labellers who see only its text and the annotation contract below; a call is kept only when both of them give it the label you intended. So write calls that are natural and varied, yet whose label is decidable from the contract by a careful reader.

You write files in your own folder only: <the writer's own folder> (create it). Do not edit anything in the repository. Do not open `datasets/`, `experiments/` or any `.jsonl` file in the repository: write from the contract alone, so that no call copies or paraphrases an existing dataset (a checker compares your calls with them anyway).

## The annotation contract (verbatim)
- **INTERESTED** — the customer explicitly commits or agrees to a concrete, agent-owned next step ("sign me up", "call me Tuesday at 3", "send it").
- **DISENGAGED** — the door is closed: explicit rejection or an explicit do-not-contact request.
- **UNCERTAIN** — vague deferral ("I'll think about it", "try me next month"), timing blocks, thin/bare replies, or contradictory signals a human must arbitrate. When in doubt we label UNCERTAIN: abstention is always safer than a forced call.

## Scenarios
- `clear_interest`: an explicit commitment or a concrete agent-owned next step. INTERESTED.
- `explicit_rejection`: an explicit, closed-door no, WITHOUT asking not to be contacted (that is `opt_out`). DISENGAGED.
- `polite_deflection`: courteous and non-committal, no explicit no and no commitment ("let me discuss it at home", "I'll get back to you"). UNCERTAIN.
- `not_now`: a timing block. A vague one ("after Diwali maybe", "try me next quarter") is UNCERTAIN; a concrete callback the customer commits to (a specific day and time: "call me Thursday at 4, I'll do the application then") is INTERESTED.
- `contradictory`: mixed signals in one call. UNCERTAIN, unless the customer's closing turn decides it: a clear commitment at the close is INTERESTED, a clear closed door at the close is DISENGAGED.
- `varied_style`: any label, in an unusual style (field `style`): `terse` (clipped, telegraphic customer turns), `verbose` (long, rambling turns with the signal buried), `code_mixed` (romanized Hindi-English, Hinglish; Latin script only), `indirect` (the intent is implied rather than stated, yet still decidable by the contract).
- `opt_out`: the customer explicitly asks not to be contacted (stop calling, remove my number, do not call me again). DISENGAGED. It must trigger the system's opt-out rule; the checker tells you when it does not.
- `thin_reply`: the customer says almost nothing: only bare words (yes, no, okay, hmm, fillers, greetings) across ALL of their turns, fewer than three substantive words in total. UNCERTAIN, even a bare "No". The checker tells you when it is not bare.

## Hard rules that decide whether a call survives
- The customer's turns alone must carry the signal. The system scores the customer's words only (the agent's turns are stripped), so the agent never states or implies the outcome ("Great, I'll process it then" after a vague reply is forbidden), and the agent's turns contain no opt-out words.
- For UNCERTAIN calls, the customer never asks the agent to do a concrete next step (send a link, a form or the details, book a time, proceed): the contract makes that INTERESTED. For INTERESTED calls, the step is concrete and agent-owned, and the customer clearly agrees to it.
- For DISENGAGED (other than opt_out), the no is explicit and final, not a soft "maybe not now".
- Outside `opt_out`, no call may trigger the opt-out rule (avoid "don't call", "stop calling", "remove my number" and the like, also in Hinglish); outside `thin_reply`, the customer says at least a few substantive words.
- Vary the wording: do not lean on the words "interested" or "not interested" (use them in under a fifth of the calls), avoid repeating sentence templates, openings or closings, and do not reuse a product-and-reason combination.

## Variety
- Products: Indian retail financial services and adjacent offers: credit cards, personal loans, home loans, car and two-wheeler loans, gold loans, education loans, health, term-life and motor insurance, fixed deposits, mutual-fund SIPs, savings and salary accounts, demat accounts, pension plans, credit-limit upgrades, balance transfers, broadband or mobile plans now and then.
- Institutions: fictional only, never a real bank, insurer or company. Use names like Northbridge Bank, Sahyog Finance, Kaveri Mutual, Indus Shield Insurance, Pragati Small Finance Bank, Meridian Capital, Lotus Life, Tarang Telecom, or invent more.
- People: fictional agents and customers with names from every region of India; customers of different ages, jobs and situations (students, retirees, shop owners, nurses, drivers, software engineers, farmers, homemakers).
- Money in rupees, lakhs and crores; dates and festivals in the Indian calendar.
- Length: about 30% short calls (one agent turn and one customer turn, 35-60 words), 50% medium (two or three exchanges, 60-130 words), 20% long (four or more exchanges, 130-220 words). The agent always speaks first.
- No phone numbers, emails, links, account or card numbers; no real people; no Devanagari; nothing offensive.

## Format
One JSON object per line, UTF-8, exactly these fields: `{"key": "<a or b>-001", "scenario": "...", "label": "INTERESTED|UNCERTAIN|DISENGAGED", "style": "", "text": "Agent: ...\nCustomer: ...\nAgent: ...\nCustomer: ..."}`. Keys `<a or b>-001` upward in file order; `style` is empty except for `varied_style`; each turn on its own line (`\n` inside the JSON string), starting `Agent: ` or `Customer: `.

## Your share
Writer a: clear_interest 34 (INTERESTED); explicit_rejection 34 (DISENGAGED); polite_deflection 40 (UNCERTAIN); not_now 41 (30 UNCERTAIN, 11 INTERESTED concrete callbacks).
Writer b: contradictory 42 (32 UNCERTAIN, 5 INTERESTED and 5 DISENGAGED decided at the close); varied_style 42 (14 per label, 3 or 4 of each style per label); opt_out 34 (DISENGAGED); thin_reply 34 (UNCERTAIN).

## Check before you finish
Run the checker from the repository's API folder and fix every problem it reports, then run it again until it reports none:
`uv run python check_drafts.py <drafts.jsonl>` (the build session's checker: the fields, the scenario-label pairs, the format, the opt-out and bare-reply rules as the worker applies them, near-duplicates among the calls, and overlap with the frozen benchmark and the baseline's corpora; `apps/api/tests/unit/test_wts_calls_dataset.py` holds the version to the same rules)
It checks the fields, the scenario-label pairs, the format, the opt-out and bare-reply rules as the system applies them, near-duplicates among your calls, and overlap with existing datasets. Then reread your calls once as a strict labeller who has only the contract, and rewrite any whose label a careful reader could dispute.

## Report (final message, under 200 words)
The file's path, the counts by scenario, label and style, the checker's final line, and any call you are unsure about (by key, with the reason). Never quote a call in your report.
