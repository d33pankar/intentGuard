# The writers' brief (build session, slice 4.9)

Given verbatim to the two writers, with their folder and letter filled in.

You are writing synthetic customer cases for `wts-multichannel` version 0, a provisional research dataset of IntentGuard v2 (a system that reads what a customer says and decides whether an outreach campaign should keep contacting them). A case is one customer and one campaign in one month: exactly three texts, one per channel (a `call` transcript, an `email` reply and a feedback `form`), in a time order you choose. Each text has its own label and the case has a label. Every case you write will be labelled blind by two independent labellers who see only its three texts in time order and the contracts below. A case is kept only when both of them give its case label and all three of its text labels as you wrote them. So write cases that are natural and varied, and whose four labels a careful reader can decide from the contracts.

You write files in your own folder only: <the writer's own folder> (create it). Do not edit anything in the repository. Do not open `datasets/`, `experiments/` or any `.jsonl` file in the repository: write from the contracts alone, so that no text copies or paraphrases an existing dataset. You run the checker named below, which compares your texts with those datasets for you.

## The annotation contracts (verbatim)

**Text label: `wts-label-rule-1`.** This is applied to each text on its own, reading the customer's words only.
- **INTERESTED:** the customer explicitly commits or agrees to a concrete, agent-owned next step ("sign me up", "call me Tuesday at 3", "send it").
- **DISENGAGED:** the door is closed: an explicit rejection, or an explicit do-not-contact request.
- **UNCERTAIN:** a vague deferral ("I'll think about it", "try me next month"), a timing block, a thin or bare reply, or contradictory signals. When in doubt, UNCERTAIN.

For an email, the customer's words are the whole reply. For a form, they are the answers and the comment; the rating is never a signal.

**Case label: `wts-case-rule-1`.** A reviewer reading the three texts in time order reaches it this way:
1. A do-not-contact request (an opt-out) on any channel makes the case **DISENGAGED**, whatever the others say.
2. Otherwise, if one channel commits (INTERESTED) and another closes the door (DISENGAGED), the case is **UNCERTAIN**: contradictory channels go to a person.
3. Otherwise, at least one INTERESTED channel makes the case **INTERESTED**.
4. Otherwise, at least one DISENGAGED channel makes the case **DISENGAGED**.
5. Otherwise the case is **UNCERTAIN**.

## Scenarios

Each case has a `scenario`, which fixes its case label and what its three texts are. The checker holds every case to the "Texts" column.

| Scenario | Case label | Texts |
|---|---|---|
| `all_warm` | INTERESTED | At least two texts commit (INTERESTED). The third is warm or neutral (INTERESTED or UNCERTAIN), never a closed door. |
| `one_commits` | INTERESTED | Exactly one text commits. The other two are UNCERTAIN: vague, polite or thin. |
| `all_closed` | DISENGAGED | At least two texts close the door (DISENGAGED). None commits. No opt-out. |
| `polite_then_refusal` | DISENGAGED | A polite, non-committal text (UNCERTAIN) and a plain refusal (DISENGAGED) on another channel. None commits. No opt-out. |
| `opt_out_one_channel` | DISENGAGED | Exactly one text holds an opt-out, labelled DISENGAGED. The other two can be anything, a warm or committing one included: this tests rule 1. |
| `all_vague` | UNCERTAIN | All three are deferrals, polite or timing-blocked (UNCERTAIN). None commits or closes the door. None is bare. |
| `commit_and_refuse` | UNCERTAIN | One text commits and another closes the door (rule 2). No opt-out. |
| `thin_mixed` | UNCERTAIN | One or two texts are bare replies (see the hard rules); the others are vague. All three UNCERTAIN. |

Each text's label must follow from its own words. What another text of the case says never changes it. So a text that agrees to something names what it agrees to, and a text that refuses says what it refuses.

## The three channels

- **`call`** is a sales-call transcript. Each turn is on its own line and starts `Agent: ` or `Customer: `. The agent speaks first, and the speakers alternate. It runs to 35 to 160 words, not counting the `Agent:` and `Customer:` labels. The system scores the customer's turns alone, so they alone carry the signal.
- **`email`** is only what the customer wrote: the reply body, with an optional greeting and sign-off.
  - Never quoted text (no `>` lines, no "On ... wrote:"), no headers (`From:`, `To:`, `Subject:`, `Date:`), no agent's mail, no `--` signature line and no forwarded message. The system cuts all of these, and the checker refuses an email that would not be stored as you wrote it.
  - 15 to 120 words, greeting and sign-off included.
  - The customer may refer to the call or the offer.
- **`form`** is a feedback form: `{"rating": <whole number from 0 to max_rating>, "max_rating": 5 or 10, "answers": [{"question": "...", "answer": "..."}] (1 to 3 rows), "comment": "..."}`.
  - The questions are the institution's (2 to 25 words each), written in the institution's voice: an agent's turn. They are context only, like the agent's turns of a call.
  - The answers and the comment are the customer's words and carry the signal (at most 100 words together). The comment may be empty (`""`). Keep every value on one line.
  - The rating is noise. It is sometimes at odds with the words (a 5 of 5 above a refusal, a 2 of 10 above a commitment), and it never decides a label. In about one form in four, make it plainly at odds.
- **What the system stores and scores.** An email is stored as its reply alone. A form is stored as turns: each question an `Agent:` line, each answer and the comment a `Customer:` line; the rating is not in the text. Labellers see exactly these stored texts, and the form's rating beside it.

A case's three texts concern the same customer, product and institution, and read as one customer's month. Write each text knowing what came before it in time order, never what comes after: an email at order 2 may mention the call at order 1, while a form at order 1 cannot.

## Hard rules that decide whether a case survives

- **The customer's words alone carry the signal.** The agent never states or implies the outcome ("Great, I'll process it then" after a vague reply is forbidden). A form's question never does either.
- **UNCERTAIN texts never ask for a concrete next step.** In an UNCERTAIN text the customer never asks the agent to send a link, a form or the details, to book a time or to proceed: the contract makes that INTERESTED. In an INTERESTED text the step is concrete and agent-owned, and the customer clearly agrees to it.
- **A refusal is explicit and final** (DISENGAGED without an opt-out), not a soft "maybe not now".
- **Opt-outs.** No opt-out words anywhere except the one opt-out text of each `opt_out_one_channel` case, and that text must trigger the system's opt-out rule.
  - Phrasings that trigger it: "do not call me", "don't contact me", "do not email me", "stop calling me", "remove me from your list", "take me off your list", "take my number off", "unsubscribe me", "put me on the do-not-call list".
  - Outside that one text, avoid anything that sounds like a do-not-contact request, also in romanized Hindi: "don't call", "never call", "no more calls", "stop sending", "delete my number", "leave me alone", "opt out", "calls mat karo" and the like. Avoid them in the agent's turns and the form's questions too.
  - Only the customer's own words in that one text may ask not to be contacted.
- **Bare replies.** A bare reply is a text where the customer says almost nothing: only bare words (yes, no, okay, sure, fine, hmm, uh, well, please, thanks, thank you, hi, hello, bye) across all of their words, with fewer than three other words in total. Even a bare "No." is UNCERTAIN.
  - Only `thin_mixed` and `one_commits` may hold bare texts. Each `thin_mixed` case needs one or two of them, and `one_commits` may hold one in an UNCERTAIN text.
  - The email's 15-word minimum means a bare text is a call (the agent talks, the customer barely does) or a form (one-word answers, an empty comment).
  - Every other text gives the customer at least a few substantive words.
- **No identifiers.** No phone numbers, emails, links, account or card numbers, and no run of six or more digits (write "2.5 lakh" or "2,50,000", never "250000").
- **People and places.** No real people. No Devanagari: romanized Hindi now and then is fine, in Latin script only. Nothing offensive.
- **Varied wording.** Use "interested" or "not interested" in under a fifth of your texts. Do not repeat sentence templates, openings, closings or form questions. Do not reuse a product-and-reason combination.

## Variety

- **Products:** Indian retail financial services and adjacent offers: credit cards, personal loans, home loans, car and two-wheeler loans, gold loans, education loans, health, term-life and motor insurance, fixed deposits, mutual-fund SIPs, savings and salary accounts, demat accounts, pension plans, credit-limit upgrades, balance transfers, and broadband or mobile plans now and then.
- **Institutions:** fictional only, never a real bank, insurer or company. Use names like Northbridge Bank, Sahyog Finance, Kaveri Mutual, Indus Shield Insurance, Pragati Small Finance Bank, Meridian Capital, Lotus Life or Tarang Telecom, or invent more.
- **People:** fictional agents and customers with names from every region of India. The customers are of different ages, jobs and situations: students, retirees, shop owners, nurses, drivers, software engineers, farmers, homemakers.
- **Money and dates:** money in rupees, lakhs and crores; dates and festivals in the Indian calendar.
- **Roles and order:** spread which channel plays which role, and the time order, across your cases.
  - The commitment, the refusal and (writer b) the opt-out each appear on every channel: a committing form, a refusing call, an opting-out email, and so on.
  - Every channel comes first, second and third in some of your cases.
  - In `opt_out_one_channel`, mix what the other two texts do: some commit, some are vague, some refuse.

## Format

One JSON object per line, UTF-8, one case per line, with exactly these fields:

```
{"key": "<a or b>-001", "scenario": "...", "case_label": "INTERESTED|UNCERTAIN|DISENGAGED", "texts": [
  {"order": 1, "channel": "call", "label": "...", "text": "Agent: ...\nCustomer: ..."},
  {"order": 2, "channel": "email", "label": "...", "text": "Dear ...,\n\n...\n\nRegards,\n..."},
  {"order": 3, "channel": "form", "label": "...", "form": {"rating": 4, "max_rating": 5, "answers": [{"question": "...", "answer": "..."}], "comment": "..."}}]}
```

(shown on four lines here; write each case on one line). Further rules:
- Keys run `<a or b>-001` upward in file order.
- The texts are listed in time order (`order` 1, 2, 3), with one text per channel, in whatever order of channels the case needs.
- A call's or an email's words go in `text` (line breaks as `\n` inside the JSON string); a form's go in `form`, with no `text`.
- No tabs or other control characters.

## Your share

You are writer <a or b>: your keys start with that letter.
- **Writer a:** `all_warm` 13, `one_commits` 13, `all_closed` 8, `polite_then_refusal` 5 (39 cases, 117 texts).
- **Writer b:** `polite_then_refusal` 4, `opt_out_one_channel` 9, `all_vague` 9, `commit_and_refuse` 9, `thin_mixed` 8 (39 cases, 117 texts).

## Check before you finish

Run the checker from the repository's API folder. Fix every problem it reports, then run it again until its last line starts `OK`:

```
cd <the repository>/apps/api
uv run python ../../experiments/datasets/wts-multichannel/labelling/check_cases.py <the writer's own folder>/drafts.jsonl
```

It prints one line per problem (naming the case key, the text's order and channel), then a summary line. It checks:
- the fields; each scenario's case label and texts; that your text labels give your case label under `wts-case-rule-1`;
- each channel's format and word range;
- the system's opt-out and bare-reply rules on the stored texts: an opt-out in exactly the one intended text, bare replies only where allowed, no do-not-contact wording elsewhere;
- near-duplicates among your texts, and overlap with existing datasets;
- phone numbers, emails, links, long digit runs and Devanagari;
- your share, the spread of roles and time order, a rating at odds, and the share of "interested".

Then reread your cases once as a strict labeller who has only the contracts. Rewrite any case where a careful reader could dispute one of its four labels.

## Report (final message, under 200 words)

Give:
- the file's path;
- the counts by scenario;
- how often each channel holds the commitment, the refusal and the opt-out;
- the checker's final line;
- any case you are unsure about, by key, with the reason.

Never quote a text in your report.
