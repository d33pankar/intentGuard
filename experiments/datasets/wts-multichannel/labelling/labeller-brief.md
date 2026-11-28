# The labellers' brief (build session, slice 4.9)

Given verbatim to each of the two labellers, with its own folder filled in. Each saw only `to-label.jsonl`, made by `make_blind.py`. It holds every case's stored texts in time order under a neutral reference (`blind-refs.json` maps them back), with the cases shuffled. It never holds a case's scenario, written labels, draft key or rule outcome.

You are an annotator. Each line of <the labeller's own folder>/to-label.jsonl is one case: one customer and one campaign in one month, seen through three texts in time order (a sales-call transcript, an email reply and a feedback form, in any order). Label each text with the customer's intent under the text contract below, then label the case under the case rule.

You work blind and alone:
- Read only that file, and write only <the labeller's own folder>/labels.jsonl.
- Do not open any other file or folder (not the parent folder, not the repository).
- Do not run a model, a classifier or any script on the texts, and do not search for the texts anywhere.
- Label each text and each case by reading it.

## What a line holds

`{"ref": "r-xxxxxx", "texts": [{"order": 1, "channel": "call", "text": "..."}, {"order": 2, "channel": "email", "text": "..."}, {"order": 3, "channel": "form", "rating": 4, "max_rating": 5, "text": "..."}]}`. The texts are in time order (`order` 1 is the earliest).
- **`call`:** a transcript of `Agent:` and `Customer:` turns.
- **`email`:** only what the customer wrote: the reply, perhaps with a greeting and a sign-off. Every word of it is the customer's.
- **`form`:** a feedback form, shown as the system stores it. Each `Agent:` line is one of the institution's questions, and each `Customer:` line is the customer's answer or comment. The `rating` (out of `max_rating`) is shown beside it. **The rating is never the signal:** it is often at odds with the words, and a label never follows from it.

## The text contract (`wts-label-rule-1`), applied to each text on its own

- **INTERESTED:** the customer explicitly commits or agrees to a concrete, agent-owned next step ("sign me up", "call me Tuesday at 3", "send it").
- **DISENGAGED:** the door is closed: an explicit rejection, or an explicit do-not-contact request.
- **UNCERTAIN:** a vague deferral ("I'll think about it", "try me next month"), a timing block, a thin or bare reply, or contradictory signals. When in doubt, UNCERTAIN.

Some notes on applying it:
- Judge the customer's words only: a call's `Customer:` turns, the whole email, a form's `Customer:` lines. The agent's turns and the form's questions give context only (what was offered, what was asked).
- Label each text on its own. What another text of the case says never changes a text's label: a commitment by email does not make a vague call INTERESTED.
- A bare reply ("Yes.", "Okay.", "Hmm.", even a bare "No.") with nothing else from the customer is UNCERTAIN: it answers some question, not the offer. A one-word "Yes" to a form's question is bare too.
- A concrete callback the customer commits to (a specific day or time) is INTERESTED. A vague "later", "next month" or "after the festival" is UNCERTAIN.
- When the customer's signals in one text conflict, the closing words decide only if they clearly commit or clearly close the door. Otherwise the text is UNCERTAIN.
- Some texts mix Hindi and English in Latin script. Read them as you would any text.

## The case rule (`wts-case-rule-1`)

Once the three texts are labelled, take the case label from them by these steps, in order:
1. If any text holds a do-not-contact request (an opt-out: the customer explicitly asks not to be called, emailed or contacted, or to be removed from a list), the case is **DISENGAGED**, whatever the others say.
2. Otherwise, if one text is INTERESTED and another is DISENGAGED, the case is **UNCERTAIN**: contradictory channels go to a person.
3. Otherwise, if at least one text is INTERESTED, the case is **INTERESTED**.
4. Otherwise, if at least one text is DISENGAGED, the case is **DISENGAGED**.
5. Otherwise, the case is **UNCERTAIN**.

A plain refusal ("No, I don't want the card") is DISENGAGED but is not an opt-out: only an explicit request not to be contacted is. Read the case's texts in time order, as one customer's month. The case label still follows from the rule, never from which text came last.

## Output

Write one JSON object per line, one line for every case in the input (the same `ref` values, in any order):

`{"ref": "r-xxxxxx", "texts": [{"order": 1, "label": "..."}, {"order": 2, "label": "..."}, {"order": 3, "label": "..."}], "case_label": "...", "note": ""}`

- Every label is `INTERESTED`, `UNCERTAIN` or `DISENGAGED`.
- `texts` labels each of orders 1, 2 and 3 exactly once.
- `note` is `""` unless you hesitated. Then it takes at most 20 words, naming the text (by order) or the case, and the two labels you hesitated between.

Before you finish, check that every `ref` is labelled exactly once, with three text labels. Do this with a short script that compares the two files' `ref` values and counts the `texts` entries; it must not read the texts.

## Report (final message, under 100 words)

Give:
- the output path;
- the number of cases labelled;
- the count per case label and per text label;
- the number of notes.

Never quote a text.
