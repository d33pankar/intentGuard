# ADR-0037: Multilingual guards

Status: accepted · Date: 2026-11-23 · Slice 4.12 (`11-phase-4-plan.md`, "Guards"; open question 21)

## Context
The guards decide a text before any model (ADR-0012): an explicit opt-out is a stop, a lone
yes or no abstains. Both were English. A customer who says "dobara phone mat karna" or
"मेरा नंबर हटा दो" reached the model, and with an LLM scorer (ADR-0036) the text of that
opt-out would have left the stack, which slice 4.10 exists to prevent for English. The
bare-reply rule counted `[a-z]+` words, so a Devanagari sentence had none and was always
taken for a bare reply: the model never judged it.

A guard is deterministic and can stop a customer, so a wrong pattern is a false stop. Every
run key hashes the guards (ADR-0028), so a changed pattern moves every published number's
key, and the benchmark's numbers must not move.

## Decision

### Versioned guard sets
- A guard set is chosen by name. **`v1`** is exactly the rules `domain.signals` holds
  today: its `guard_definition()` and its hash
  (`cfde685813e932524c913fe3ca5e1aeb40e089e86e7e00f271b11f43fadcca07`) are what every key
  recorded since slice 4.0 contains. **`v2`** is `v1` plus the Hindi rules below. A set is a
  `domain.guards.GuardSet`: its two rules, its definition and the hash of that definition
  (`rules_sha256`). `scoring.pipeline.parameters(guards)` reports the set's own hash, so
  `pipeline.assess`, `decided_by_guard`, `needs_model` and `opt_out_guard` take the set
  (default `v1`), and a key moves with it.
- `v1` is not copied: `GuardSet` v1 *is* `signals.opt_out_detected`,
  `signals.bare_response_detected` and `signals.guard_definition`. Nothing about it can
  drift from the keys it was recorded with. Its hash is pinned in three tests
  (`test_opt_out_rule.py`, `test_guard_sets.py`, `test_guard_keys.py`).

### Experiments
- A run config may name `guards = "v2"` (an `eval`, `calibrate`, `threshold` or `fusion`
  config, and a `train` config, which leaves out the train items the set's guards decide). A
  config that names none means `v1`: its keys and the config recorded in its run are what
  they were (`configs.parsed_config` leaves `guards` out while it is the default).
- `tests/unit/test_guard_keys.py` recomputes the config and method keys of every export
  committed under `experiments/` (104 of them: every kind) from what each recorded, and
  compares them with the keys it carries. `tests/unit/test_guard_sets.py` holds `v2` to
  decide every English text of the frozen benchmark, `wts-calls` and `wts-multichannel` as
  `v1` does, so a `guards = "v2"` rerun of an English config reproduces its guard decisions.
- A `threshold` selection's source must have been scored by the guard set the threshold
  config names (the source's key is checked against this build's key for that set).

### Live scoring: the set is the communication's, settled at ingest
- `GUARD_SET` (environment, validated at start, default `v1`) names the set a communication
  ingested **now** is settled with. Ingest reads it once (`core.guards.configured_guards`),
  writes the name on the communication (`communications_communication.guard_set`, in the
  `INSERT`, as it writes `requested_model_version`) and routes its scoring job by that set
  (`pipeline.needs_model`). Nothing updates the column afterwards.
- **Every later reader uses the communication's name, never its own process's setting**
  (`core.guards.guards_named(communication.guard_set)`): the scoring job, a shadow job, the
  guard retry of a communication that failed unguarded and a provider batch's guard check.
  The sweep, the backstop and `recompute` route by SQL and read no guard. A rollout changes
  the api and each worker in turn, so for a while they disagree; by construction that cannot
  send a stop out. With the api on `v2` and a worker on `v1`, a Hindi opt-out of an LLM version
  is routed to `scoring` as guard-decided and decided by `v2` there: the first version of this
  slice read the worker's own setting, took the text for one the model must judge, refused the
  call (`LlmWrongQueueError`), retried it on `llm` and sent it to the provider
  (`test_guard_set_settled.py` holds both directions). With the api on `v1` and a worker on
  `v2`, a communication ingested under `v1` is read by `v1` to the end: routed to `llm` as the
  model's, one answer from the provider, nothing refused. A communication keeps the rules it was
  ingested under, which is also what makes `guard_set` on its assessment a true record.
- Scans hold the code to it (`tests/unit/test_guard_reach.py`): live code (`communications`,
  `decisions`, `worker`, and the pipeline) reaches the rules only through a set, so no module
  imports a rule of `domain.signals`, a Hindi list or a set by name; the process's setting is
  read by ingest alone; every `guards_named` is given a communication's `guard_set`; every call of
  `assess`, `decided_by_guard`, `needs_model` and `opt_out_guard` names the set; the pipeline
  names `v1` only as a default; nothing rewrites `guard_set`. A scan is itself tested on a
  snippet that breaks every rule.
- Compose gives one `GUARD_SET` to every service anyway (the shared `x-api-env`), and CI asserts
  it; `docs/runbooks/guard-sets.md` says how to switch.
- **The default stays `v1`.** v2 counts as a rule only after a Hindi speaker has reviewed
  its lists (open question 21), so switching `GUARD_SET` to `v2` is the product owner's
  decision, made after that review and after a measurement (a `guards = "v2"` config run on
  `wts-hinglish`).
- Each assessment records the set that read it: `communications_assessment.guard_set` and
  `communications_shadowassessment.guard_set` (`communications/0016`, `ADD COLUMN ... DEFAULT
  'v1'`; the tables are append-only, so no backfill), and the communication its own
  (`communications/0017`, the same kind of column). Before and after a switch is a query.

### The v2 rules
The lists are in `domain/hindi_words.py`; the patterns and the logic in
`domain/guards_hindi.py`. Text is read as the guards always read it: NFKC, whitespace
collapsed, lower case. NFKC decomposes the nukta letters (क़ is क and a nukta), so a pattern
holds the mark and tolerates its absence ("फ़ोन" and "फोन"). `\b` is no boundary in Devanagari
(a vowel sign is no `\w`), so those patterns use their own.

**Turns and sentences.** Newlines collapse, so the scoped text is `Customer: ...` turns in one
line. A *turn* is what one `Customer:` label opens (a text with no label is one turn; a turn
label is found with `speakers.TURN_RE`, and a NUL, which no text holds, marks the cut). A
*sentence* is what `. ! ? … ।` ends. A request is found in one sentence; what qualifies it is
read in the whole turn, so "Abhi main busy hoon. Dobara call mat karo. Shaam ko baat karte
hain." and an unpunctuated "abhi busy hoon dobara call mat karo" are both left to the model,
while a qualifier in *another* turn does not count. A sentence that ends in "?" asks and
never stops; a question word ("kab", "kyun", "kaise", "kisne", "kaun") in the turn is a
qualifier too, which catches the denial "maine kab kaha call mat karna" with no mark.

**What stops** (each in romanized Hindi and Devanagari):
- *A refusal of calls with a word that says it is for good, directly before it.* "call mat
  karo", "phone mat karna", "mujhe call mut kijiye", "कॉल मत करो" stop only as "dobara call mat
  karna", "aage se phone mat karna", "phir se call mat karo", "ab se call mat karo", "kabhi bhi
  call mat karna" (दोबारा, फिर से, आगे से, अब से, कभी भी), at most one particle between the marker
  and the channel ("dobara mujhe call mat karna", "ab se please ..."), or "kabhi" between the
  channel and "mat" ("call kabhi mat karna", "कॉल कभी मत करना"). **The marker is part of the
  pattern, not a word somewhere in the sentence**: the first version accepted it anywhere, and
  "phir kabhi baat karte hain, call mat karo" ("some other time"), "aage se itna late call mat
  karna" and "dobara is number par call mat karna, mobile pe karna" stopped. These markers
  were dropped because they say little of the future for good: "kabhi" alone ("kabhi kabhi
  theek hai ..."), "bilkul" ("haan bilkul chahiye, par call mat karo"), "never", "always",
  "hamesha", "aaj se" ("aaj se main bahar ja raha hoon"), "phir kabhi", "abhi se", "kabhi
  nahi". Without a marker a refusal of calls goes to the model: a bare "call mat karo" is
  usually about now ("gaadi chala raha hoon, call mat karo"), and no list of situations is
  complete. Only calls are refused here: "email mat bhejna", "sms band karo", "message nahi
  chahiye" are not stops.
- *Stop calling*: "call karna band karo", "calls band karo", "call karna stop karo" (not
  "incoming calls band kar do": a telecom setting; not "baar baar call karna band karo" or "ab
  call karna band karo": a missed stop is the model's, precision first).
- *Unsubscribe*: "unsubscribe kar do", "opt out kar do"; *do not disturb*: "dnd mein daal
  do", "do not call list mein mera number daal do", "dnd activate kar do".
- "mujhe list mein mat rakhna".
- *A removal from the speaker's own list*: "mujhe list se hata do", "mera number hata do",
  "meri details delete kar do", "aapki list se mera naam hata do". A list is the speaker's when
  nothing is named or "aapki", "calling", "contact", "is" ... precedes it; "defaulter list" and
  "dnd" are not ("mera number dnd se hata do" asks to *leave* the do-not-disturb register, the
  reverse). A removal that names where it comes from names a contact list: "nominee se mera naam
  hata do", "bank account se mera number hata do" are not stops, "mera number hata do" is
  (no source). "nikalna" is no removal: "meri details nikaliye" asks to pull them up.

**What the model keeps.** Any of the above is left to it when its turn holds a *qualifier*: a
time ("abhi", "kal", "shaam ko", "sunday", "office hours", "baar baar", "is week", "month",
"hafta", "late", "jaldi"), how often and not whether ("itna", "itni baar"), a situation ("busy",
"gaadi", "driving", "meeting", "roaming", "incoming", "outgoing", "international"), a
condition ("agar", "jab tak", "warna"), a scope, alternative
or contrast ("is card ke liye", "doosre number par", "lekin", "instead"; and as phrases, "is
number", "us card", "mobile pe", "landline par": the thing the request is about, or another
device), reported or denied speech ("usne kaha ...", "unhone bola ...", "maine kabhi nahi kaha ki
..."), another person
("unko", "papa ko", "mere pati ko": a "ko" that is not "mujh ko"), a question word, or another
channel asked for ("call mat karo, whatsapp kar do": a channel word that no refusal reaches
over a joiner, a pronoun or a gerund, so "call ya message mat karo" refuses both, "message
karo, call mat karo" does not). A removal is also left when it gives something in exchange
("mera number hata do aur naya number likh lo": "naya", "likh", "daal", "add", "badal").
The permanence markers are no qualifiers: they are taken out of the turn before its words are
read ("ab se call mat karna": "ab" alone would be "now"). "na" is no negator (it ends a request:
"whatsapp kar do na").

**The English rule differs, and stays.** The brief for this slice read the English rule as
leaving "don't call me now" to the model. It does not: `don't (call|...) me` has no
qualifier, and v1 and v2 both stop "Don't call me now" and "do not call me before 5 pm".
Only "don't call before 5" (no "me") is left. The Hindi rule is the more careful of the
two. Changing v1 would move every key, so the English rule is changed, if at all, in a later
set.

**What the first version stopped and v2 no longer does** (a review of round 1 probed it live):
a bare "call mat karo" with a situation but no time word; a qualifier in the next sentence or
turn; "message karo, call mat karo" (the refusal of one channel read as the refusal of both);
"call mat karo, whatsapp kar do na"; another number or product ("is number par ... doosre number
par karo"); "email mat bhejna, main branch aa jaunga"; "meri details nikaliye"; "mera number dnd
se hata do"; a removal under a condition ("agar offer accha nahi laga to mera number hata dena");
"defaulter list se mera naam hata do"; the denial "maine kab kaha call mat karna?"; and
"unsubscribe karne ke liye sms stop karein 1909 par". Each is a test that must stay not-a-stop
(`tests/unit/test_guards_hindi.py`, `LEFT`). A second review found what the permanence rule
itself let through (the marker accepted anywhere, markers with other senses, "usne kaha ...",
"nominee se ...", "incoming calls band"); the paragraphs above are the fix.

**Bare replies.** The words are counted as a letter and the combining marks after it
(`domain.words`): a Devanagari syllable's matra, anusvara, chandrabindu, nukta and virama are
marks, which `\w` does not hold, so `\w+` would break "नहीं" into pieces. The tokens `haan, han,
haa, ha, ji, nahi, nahin, theek, thik, accha, acha, achha` and the greetings `namaste`,
`namaskar`, `dhanyavad`, `shukriya`, and their Devanagari forms join the English ones. A "hai"
(है) straight after a bare token is bare ("theek hai theek hai theek hai", "ठीक है"); after
anything else it is a word ("mujhe interest hai"). A "nahi" counts as a word when a word that
says something follows it, because it negates it ("mujhe nahi chahiye", "nahi chahiye"); before
a bare token it is bare ("nahi ji"). A reply that is Hindi (Devanagari, or one Hindi marker
word) needs two substantive words, not three: Hindi has no articles and ends with the verb, so
"ji haan interested hoon" is a reply that says something, and English keeps its threshold of
three, so `v1` and `v2` read every English text alike. The prompt words `boliye`, `bolo`
(बोलिए, बोलो) are bare tokens; the address words `sir`, `madam`, `ma'am` (सर, मैडम) are bare in
a Hindi reply only, since they are English words ("nahi sir", "haan sir boliye", "ji sir boliye",
"नहीं सर" are bare; "Thanks sir, send it" keeps its count). For ASCII text with no Hindi word the
words are the same as v1's.

**Cost.** Every pattern is searched in one pass: no repetition without a bound
(`test_no_pattern_repeats_without_a_bound` parses each one), and growth-ratio tests at 50k and
200k characters (a text of nothing but each pattern's opening) hold the cost linear, as 4.10's
`_GapRule` did. A trigger regex (`_TRIGGER`: the words "mat", "mut", "band", "stop" whole, the
start of "hata", "mita", "delete", "unsubscribe", "dnd" ..., and the Devanagari forms with their
own boundary) lets a text that holds none of them through with one search: "information",
"option" and "matlab" do not trigger it (`test_the_trigger_is_a_word_not_a_substring`).

### The evidence stays English
The cue lists (`signals.INTEREST_CUES`, `DISENGAGE_CUES`) are English words. Under a set that
reads Hindi (`GuardSet.hindi_evidence`, v2), a call that is Hindi or code-mixed (any
Devanagari, or two distinct romanized Hindi marker words, `guards_hindi.looks_hindi`) gets
no cue list: `Evidence.cues_skipped` is true, `cues` is empty, and the card shows the model's
verdict and the excerpt. The flag is stored in the row's evidence structure only when set,
so every row written before reads as it did. Nothing decides on a cue: the label and the
score are the same with or without it. The web card should say so
(`apps/web/src/components/communications/evidence-view.tsx`).

## Consequences
- v1 and every recorded number are untouched; v2 is a new configuration with its own hash.
- A Hindi speaker has to read `hindi_words.py` and `guards_hindi.py` before `GUARD_SET` is
  set to `v2`. Changing any word changes `V2.rules_sha256()`, which `test_guard_sets.py`
  pins, so the review and the pin move together. **For the review**, in this order:
  1. the permanence markers (`PERMANENT`): is each one really "for good"? Is anything missing
     ("kabhi nahi", "hamesha")? Is "kabhi" too weak when doubled ("kabhi kabhi")?
  2. the qualifier lists (`QUALIFIER_*`, `THIRD_PARTY_*`, `CHANGE_*`): each word sends a turn
     to the model, so a word that is too common ("ghar", "baar", "liye", "tak") costs a
     missed stop, and a missing one costs a false stop;
  3. the removal verbs and the own-list markers (`_REMOVE`, `_OWN`): "hata", "mita", "kaat"
     ("naam kaat do"), "delete" and "remove" against "nikal", which is out, and the list nouns;
  4. the stop-calling forms ("call karna band karo", "calls band karo") and DND forms: is
     "calls band karo" safe without a permanence marker?
  5. the bare tokens and the two-word threshold for a Hindi reply: does "haan mujhe chahiye"
     deserve the model? Is "nahi chahiye" a reply that says something?
  6. romanization and spelling the lists do not hold: a spelling it misses reaches the model
     (a miss, never a stop);
  7. two questions the third review left for the speaker: a condition carried by "to" with
     no "agar" ("details bhej do, pasand nahi aaya to dobara call mat karna" stops today), and
     "dnd mein daal do to kya hoga" (a question without "?", which stops today).

  A third review (2026-11-24) added "lunch", "dauran", "class", "achanak", "keh" and the
  Devanagari "टाइम", "लंच", "दौरान", "क्लास", "अचानक", "कह" to the qualifiers. With them it
  judged the lists fit to put before a Hindi speaker.
- A refusal of email, SMS or WhatsApp is no stop in v2, and a bare "call mat karo" is the
  model's. That is the price of precision; the model reads the text (and, for an LLM version,
  the text leaves the stack: the permanence rule is what keeps a Hindi opt-out in).
- Another script (Urdu, Gujarati, Bengali) or another romanization is not covered.
- `manage.py eval` always scores with `v1`; a v2 measurement is a config.

## Alternatives rejected
- **Adding the Hindi patterns to `v1`.** It would move the hash in every recorded key and
  make every published number a reproduction under another configuration.
- **One regular expression for the whole rule.** Qualifiers, other people and other
  channels are sentence-level facts that a pattern cannot read in one pass.
- **Mirroring the English rule's lack of qualifiers.** "Don't call me now" is an opt-out
  there; for a rule that cannot yet be reviewed by a speaker, a false stop costs more than
  a model call.
- **Every process reads `GUARD_SET` itself.** That was the first version: it keeps a
  rollout's api and workers in step only while nobody forgets a restart, and a mixed rollout
  sent a Hindi opt-out to a provider. The communication carries its set instead.
- **Reading each sentence for its own qualifiers.** A transcript may have no punctuation, and
  the qualifier of "call mat karo" is as often in the next sentence ("Shaam ko baat karte
  hain") as in its own. A turn is the unit.
- **Listing the situations that make "call mat karo" temporary.** The list is never complete
  ("gaadi chala raha hoon", "kuch dino ke liye"); a word that says it is for good is.
- **`\w` word boundaries and counts.** Vowel signs would end every Devanagari word early.
