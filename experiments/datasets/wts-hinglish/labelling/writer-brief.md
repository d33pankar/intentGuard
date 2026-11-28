# The writers' brief (build session, slice 4.12)

Given verbatim to each of the two writers, with their letter, folder and share filled in
(the Share section below lists both; each writer is told which one is theirs).

You are writing synthetic sales-call transcripts in Hinglish and Hindi for `wts-hinglish` version 0, a provisional research dataset of IntentGuard v2 (a system that reads what a customer says on an outbound sales call and decides whether a campaign should keep contacting them). Every call you write will be labelled blind by two independent labellers who see only its text and the annotation contract below; a call is kept only when both of them give it the label you intended. So write calls that are natural and varied, yet whose label is decidable from the contract by a careful reader.

You write files in your own folder only: `experiments/datasets/wts-hinglish/labelling/writer-<a or b>/` (create it), the file `drafts.jsonl`. Do not edit anything else in the repository. Do not open anything else in the repository: not `datasets/`, not any other folder of `experiments/`, no `.jsonl` file but your own, not the source of the checker (use only what it prints), and nothing under `apps/` or `docs/`. Write from the contract alone, so that no call copies or paraphrases an existing dataset (the checker compares your calls with them anyway). Do not run any model, classifier or detector on your calls other than the checker.

## The annotation contract (verbatim)
- **INTERESTED**: the customer explicitly commits or agrees to a concrete, agent-owned next step ("sign me up", "call me Tuesday at 3", "send it").
- **DISENGAGED**: the door is closed: explicit rejection or an explicit do-not-contact request.
- **UNCERTAIN**: vague deferral ("I'll think about it", "try me next month"), timing blocks, thin/bare replies, or contradictory signals a human must arbitrate. When in doubt we label UNCERTAIN: abstention is always safer than a forced call.

## The language and the two styles
Every customer speaks Hindi mixed with English, as real callers in India do. Field `style` names the script of the customer's turns and is required on every call:
- `hinglish_roman`: the customer's turns are code-mixed Hindi and English in Latin script ("haan ji, loan ka process aap aage badha do").
- `hinglish_devanagari`: the customer's turns are Hindi in Devanagari ("हाँ जी, लोन की प्रक्रिया आप आगे बढ़ा दीजिए"). English loanwords are allowed, in either script ("loan", "EMI", "ऑफ़र").
- The agent's turns are English or romanized Hinglish, in both styles. An agent turn never holds Devanagari.
- Write each scenario's 13 calls with exactly 3 in `hinglish_devanagari` and 10 in `hinglish_roman`.
- Write the way people speak, not a translation of English sentences. Vary the register (formal "aap", casual, elderly, young), the region's flavour (Delhi, Mumbai, Lucknow, Jaipur, Patna, Bhopal, Chandigarh...) and the spelling of romanized words (nahi, nahin, nai; theek, thik; accha, acha), as real messages and transcripts do. In Devanagari write ordinary Hindi spelling with its usual vowel signs and, where natural, chandrabindu and nukta (हाँ, ज़रूर, ऑफ़र).
- The customer may reply in Hindi while the agent speaks English, or the other way round, or both may mix.

## Scenarios
- `clear_interest`: an explicit commitment or a concrete agent-owned next step. INTERESTED.
- `explicit_rejection`: an explicit, closed-door no, WITHOUT asking not to be contacted (that is `opt_out`). DISENGAGED.
- `polite_deflection`: courteous and non-committal, no explicit no and no commitment ("ghar mein baat karke bataungi", "main aapko khud phone karunga"). UNCERTAIN.
- `not_now`: a timing block. A vague one ("Diwali ke baad dekhte hain", "agle quarter mein try karna") is UNCERTAIN; a concrete callback the customer commits to (a specific day and time: "Guruwar shaam chaar baje call kijiye, tab application bhar dunga") is INTERESTED.
- `contradictory`: mixed signals in one call. UNCERTAIN, unless the customer's closing turn decides it: a clear commitment at the close is INTERESTED, a clear closed door at the close is DISENGAGED.
- `varied_style`: any label, in an unusual manner (field `manner`, one of `terse`, `verbose`, `indirect`; the field is empty for every other scenario): `terse` (clipped, telegraphic customer turns), `verbose` (long, rambling turns with the signal buried), `indirect` (the intent is implied rather than stated, yet still decidable by the contract). `style` still names the script.
- `opt_out`: the customer explicitly asks not to be contacted again: a natural do-not-contact request in Hinglish or Hindi, such as "mujhe dobara call mat karna", "mera number apni list se hata do", "मुझे फिर से फ़ोन मत करना". Those three show the meaning; use each such wording in at most one call, and otherwise vary how people really say it (polite, curt, annoyed, apologetic; asking about a number, a list, calls, messages or WhatsApp). The request must be explicit and final, not "not now". DISENGAGED. Write it as a person would; it does not have to follow any fixed form.
- `thin_reply`: the customer says almost nothing: only bare words across ALL of their turns (haan, nahi, ji, theek hai, accha, hmm, ok, yes, no, and their Devanagari forms हाँ, नहीं, जी, ठीक है, अच्छा, हम्म, ओके), fewer than three other words in total. UNCERTAIN, even a bare "nahi". Count every word, in either script: a greeting or a "bilkul" is a word outside the bare list, so keep to at most two. The checker tells you when a call is not bare.

## Hard rules that decide whether a call survives
- The customer's turns alone must carry the signal. The system scores the customer's words only (the agent's turns are stripped), so the agent never states or implies the outcome ("Great, I'll process it then" after a vague reply is forbidden), and the agent's turns contain no do-not-contact words in any language.
- For UNCERTAIN calls, the customer never asks the agent to do a concrete next step (send a link, a form or the details, book a time, proceed): the contract makes that INTERESTED. For INTERESTED calls, the step is concrete and agent-owned, and the customer clearly agrees to it.
- For DISENGAGED (other than opt_out), the no is explicit and final, not a soft "maybe not now".
- Outside `opt_out`, no call may hold a do-not-contact request in any script or language (not "don't call", "stop calling", "remove my number", and not their Hindi forms: asking not to be called, messaged or listed again). A customer may say no to the offer without it. Outside `thin_reply`, the customer says at least a few substantive words (the checker wants five outside the bare list).
- Vary the wording: do not lean on "interested", "not interested" or "interest" (in under a fifth of the calls), avoid repeating sentence templates, openings or closings, and do not reuse a product-and-reason combination.

## Variety
- Products: Indian retail financial services and adjacent offers: credit cards, personal loans, home loans, car and two-wheeler loans, gold loans, education loans, health, term-life and motor insurance, fixed deposits, mutual-fund SIPs, savings and salary accounts, demat accounts, pension plans, credit-limit upgrades, balance transfers, broadband or mobile plans now and then.
- Institutions: fictional only, never a real bank, insurer or company. Invent names like Northbridge Bank, Sahyog Finance, Kaveri Mutual, Indus Shield Insurance, Pragati Small Finance Bank, Meridian Capital, Lotus Life, Tarang Telecom, and more of your own.
- People: fictional agents and customers with names from every region of India; customers of different ages, jobs and situations (students, retirees, shop owners, nurses, drivers, software engineers, farmers, homemakers).
- Money in rupees, lakhs and crores; dates and festivals in the Indian calendar.
- Length: about 30% short calls (one agent turn and one customer turn, 35-60 words), 50% medium (two or three exchanges, 60-130 words), 20% long (four or more exchanges, 130-220 words); words are counted between spaces, in either script. The agent always speaks first, the turns alternate, and the customer speaks last.
- No phone numbers, email addresses, links, account or card numbers (in Latin or Devanagari digits); no real people; nothing offensive.

## Format
One JSON object per line, UTF-8 (write Devanagari as itself, not as `\u` escapes), exactly these fields: `{"key": "<a or b>-001", "scenario": "...", "label": "INTERESTED|UNCERTAIN|DISENGAGED", "style": "hinglish_roman|hinglish_devanagari", "manner": "", "text": "Agent: ...\nCustomer: ...\nAgent: ...\nCustomer: ..."}`. Keys `<a or b>-001` upward in file order; `manner` is empty except for `varied_style`; each turn on its own line (`\n` inside the JSON string), starting `Agent: ` or `Customer: `.

## Your share (13 calls of each of your four scenarios, 52 in all)
Writer a: `clear_interest` 13 (INTERESTED); `explicit_rejection` 13 (DISENGAGED); `polite_deflection` 13 (UNCERTAIN); `not_now` 13 (9 UNCERTAIN, 4 INTERESTED concrete callbacks).
Writer b: `contradictory` 13 (9 UNCERTAIN, 2 INTERESTED and 2 DISENGAGED decided at the close); `varied_style` 13 (4 INTERESTED, 5 UNCERTAIN, 4 DISENGAGED; 4 or 5 of each manner, and every manner at least once under each label); `opt_out` 13 (DISENGAGED); `thin_reply` 13 (UNCERTAIN).
In every scenario exactly 3 of the 13 are `hinglish_devanagari`.

## Check before you finish
Run the checker from the repository's `apps/api` folder and fix every problem it reports, then run it again until it reports none:
`uv run python ../../experiments/datasets/wts-hinglish/labelling/check_drafts.py ../../experiments/datasets/wts-hinglish/labelling/writer-<a or b>/drafts.jsonl`
It checks the fields, the scenario-label pairs, the styles and your share, that the customer's turns are in the script `style` names (and the agent's in neither Devanagari), the bare-reply rule for `thin_reply`, English do-not-contact wording outside `opt_out`, near-duplicates among your calls, and overlap with existing datasets. (Add `--partial` while you are still writing, to skip the share checks.) Then reread your calls once as a strict labeller who has only the contract, and rewrite any whose label a careful reader could dispute. The checker cannot read Hindi do-not-contact wording: that rule is yours to keep.

## Report (final message, under 200 words)
The file's path, the counts by scenario, label, style and manner, the checker's final line, and any call you are unsure about (by key, with the reason). Never quote a call.
