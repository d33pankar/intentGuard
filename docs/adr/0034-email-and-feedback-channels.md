# ADR-0034: Email and feedback channels

Status: accepted · Date: 2026-11-22

## Context
The channels have been `call`, `email`, `chat` and `form` since Phase 1, but only text
arrived on them: nothing read an email file or a feedback form. Slice 4.6
(`11-phase-4-plan.md`; a prerequisite of EC2 and EC1c) brings both in through the same
ingest as a call, so they are resolved to a customer, masked, deduplicated, scored and
audited by one service. An `.eml` file is the most hostile input the service has read:
MIME nests, names charsets, encodes parts and carries attachments, and the standard
library's parsers have quadratic paths (RFC 2047 decoding, multipart boundaries checked
per line at every nesting level, punycode). Open questions 10 (a form's rating is not a
signal) and 22 (no mailbox: `.eml` files and JSON records only) are settled as the plan
answers them.

## Decision
- **One path.** `communications.services.ingest` stays the only writer. `IngestRequest`
  gains `form`; a `.eml` is parsed first (`read_email`) and its fields filled
  (`with_email`); the masking, replay rules, identity resolution, validation policy and
  audit event are unchanged. Only what the customer wrote is a communication: an
  outbound campaign email is a contact attempt, and since ingest cannot tell direction,
  the API descriptions say so.
- **Parsing an email** (`domain/email_text.py`, pure, the standard library's `email`
  package with the `compat32` policy, whose headers are plain strings):
  - Before the parser runs: at most 1 MiB and 100,000 line breaks.
  - While it runs: the standard parser is super-linear on its own. It reads a part's
    headers again for every child it builds, so many headers, or a long
    `Content-Type`, times many parts cost tens of seconds for a few hundred KiB; and it
    decodes an RFC 2231 boundary (`boundary*=punycode''...`) with the charset that
    parameter names, punycode's quadratic decoder included. So the parser builds its
    parts with a message factory (`compat32.clone(message_factory=...)`) that counts
    them as they are built (at most 100), and each part refuses, as it is built, its
    1,001st header, a `Content-*` header over 4,096 characters, nesting past 10 deep,
    and a boundary whose RFC 2231 charset is unknown or no mail's, before the standard
    library decodes it. Long headers nothing reads (`X-*`, `Received`) are allowed. The
    parse is then linear in the bytes: a line is checked against at most 11 enclosing
    boundaries, a child reads at most 1,000 headers of at most bounded length, and at
    most 100 parts are built. (The first version counted `boundary=` and `message/`
    anywhere in the bytes before parsing, which refused plain emails that mentioned
    them and bounded neither multiplier.)
  - After it: every header that is read (`From`, `Date`, `Subject`, `Message-ID`, the
    parts' `Content-*`) is at most 4,096 characters before it is decoded (RFC 2047
    decoding is quadratic beyond). A header must be UTF-8 (RFC 6532), except `From`,
    whose address alone is read, so a display name in an unlabelled charset is no reason
    to refuse; an unlabelled 8-bit subject, which would be stored, is refused. Encoded
    words are decoded one by one (Q or B, the charset checked as a body's is), and the
    text around them is kept as written.
  - The body is the first inline `text/plain` part, else (or when it is blank) the first
    inline `text/html` part reduced to text (`domain/html_text.py`: `html.parser`,
    scripts, styles and titles dropped, block elements ending lines, `<blockquote>`
    lines quoted `> `, at most 100,000 parser events), an HTML part of at most 256 KiB
    (the parser's memory grows several hundred times a crafted part's size: 1 MiB of
    bare attributes cost 314 MiB). Text that CSS hides is read like any other, so the
    plain part is preferred where there is one. Attachments (a disposition of
    `attachment`, a file name, a type other than plain text and HTML, an attached
    message) are counted and never read; an attached message is never opened.
  - The transfer encoding is 7bit, 8bit, binary, base64 (decoded leniently, as clients
    do) or quoted-printable; anything else is refused. The charset is checked before
    any payload is read, and the payload is only read as bytes: the parser's own text
    view decodes with the named charset, punycode's quadratic decoder included. A
    charset Python does not know, or one no mail names (`punycode`, `idna`, the escape
    codecs, the bytes-to-bytes codecs), is refused, never guessed; no charset means
    UTF-8. Decoding is strict; a NUL or a lone surrogate is refused.
  - A `Date` before 1990-01-01, or one a datetime cannot hold in UTC, is refused (422),
    as a future one is at ingest; a `Date` that is not a date is absent (the event time
    falls back as for any text).
  - Every way to fail is an `EmailRefusedError` with a `Refusal` reason and a fixed
    message that never repeats a byte of the message (a hypothesis test holds that no
    input raises anything else; the shapes above are timed in the tests).
- **The customer's own words** (`domain/email_reply.py`, `reply_text`, linear,
  idempotent): a quoted line (`>`) goes, and so does the "On <date> ... wrote:"
  attribution (one line or wrapped onto two, with a digit) that introduces a `>` quote;
  the sender's lines around them stay, so an inline or a bottom-posted reply keeps its
  words (the first version cut everything after the first attribution, which stored an
  inline "stop emailing me" nowhere). The text is then cut at the first signature
  delimiter (`-- `), "-----Original Message-----" or forwarded-message line, attribution
  that introduces no quote (a client that quotes without marks), or quoted header block
  (a `From:` line with a `Sent:`, `Date:`, `To:`, `Cc:` or `Subject:` line among the
  next four) unless that block opens the text, past any leading `Subject:` lines (a
  pasted message's own header). How many lines (not blank) were left out is counted,
  never kept. A marker's look-ahead only sees fewer lines on a second pass, so the rule
  is idempotent (a 100,000-case fuzz holds it).
- **Every word of an email is its sender's.** `email_words`, which ingest applies to
  every `email` text (it leaves a parsed `.eml`'s text unchanged and keeps a pasted
  thread's reply alone), normalizes the text as the pipeline reads it, keeps the reply,
  and turns every turn label's colon into RATIO (U+2236, which looks like one, survives
  NFKC and is no `:`), character for character: an "Agent:" in an email's prose cannot
  then make the speaker scope drop the rest of it, an opt-out included. Forms use the
  same rule for their values. A label is made inert wherever it occurs, inside a word
  too ("43210agent:"), and again after masking, since a mask gives such a label the word
  boundary the pipeline's turn rule needs ("[phone]agent:"); a rendered form keeps its
  own line labels then (`feedback.inert_values`). NFKC can expand a text 18 times
  (U+FDFA): the folded length is capped as soon as NFKC returns (2 MiB characters for
  an email; refused as too long), an email text is checked again as any text is after
  it, and `domain.text.normalize_text` drops controls in one regular expression before
  NFKC runs, so its result is normalized and a second pass changes nothing.
- **The scored text** is the reply, with `Subject: <subject>` first unless the subject is
  empty or starts `Re:`, `Fwd:` or `Fw:` (they echo the agent's). A message with no words
  left is refused as empty: a reply that is only a quote, or a forward with nothing of
  the sender's.
- **Fields of an email.** The sender (`From`, normalized; none when it holds no valid
  address) is the email identifier unless the request names a MID, phone or email.
  `From` is not authenticated and no `Authentication-Results` header is read: the
  uploader (a member, a key, the organization's inbox) is trusted as for calls, so a
  forged sender files the message under the address it names, and a forged "stop" errs
  towards contacting a customer less. `Date` is the event time unless a time or date is
  given. `interaction_ref` is `msgid:` and the first 32 hex digits of the SHA-256 of the
  sender's normalized address and the Message-ID (whitespace removed) unless one is
  given: a resent email is a replay, two senders' emails that share an id are two, and
  the reference, which retention keeps, holds no address. A replay found by such a
  reference must be the same customer's (a request naming another is 409
  `email_stored_for_another_customer`; one naming nobody, or an identifier that is not
  valid, is refused as incomplete as any submission is), and an email with a reference
  is never a replay
  by its words (its derived key is made of the reference, not the text hash), so two
  emails that both say "Stop." are two. A `.eml` upload's channel is `email`; a channel
  named beside it must be.
- **The product of an email** a batch or the inbox leaves open is read from its subject
  only (its code as a word, or its name: an outbound campaign mail's subject, which a
  reply echoes), never from its body, which the sender writes and could otherwise use
  to pick the campaign; the extract preview fills `product_id` the same way. A single
  upload names its product.
- **What is stored.** The text is the scored text, masked when masking is on (the
  sender among the submitted emails). The raw object of an email is that stored text,
  for any email (a `.eml`, or a `.txt` on the `email` channel), never the file it came
  in: no header, encoded part or attachment outlives the purge, and masking, which reads
  text, cannot be defeated by an encoding. `metadata` holds only
  `{"email": {"attachments": n, "quoted_lines": k}}` for a `.eml`.
- **Who may make the service parse.** `communications_extract` and
  `communications_upload` check `communications.ingest` before the file is read, and
  both are throttled as writes (`ActorRateThrottle("write")`), since they parse
  outsiders' bytes. A zip's emails are parsed in its upload's request, bounded by each
  member's limits, the linear parser, the batch limits (100 MiB expanded, 10,000
  records) and the write throttle; the inbox reads loose `.eml` files with the same
  per-file limits in its job. There is no total of a zip's email lines (the first
  version had one, which refused ordinary mailbox exports and bound nothing the
  per-file limits do not). The extraction preview's email pattern is bounded as the
  masking one is, since an email's text now reaches it from outside (it was quadratic:
  about 33 seconds at 200,000 characters).
- **A feedback form** (`domain/feedback.py`): `FormSubmission` holds an optional
  `rating` (0 to its scale) and `max_rating` (1 to 100), up to 20 question and answer
  pairs (500 and 5,000 characters) and a comment (20,000); building one out of bounds
  raises `FormRefusedError` naming the field. `render` writes each answered question as
  an `Agent:` line, each answer and the comment as a `Customer:` line, every value
  normalized (NFKC first, which folds a full-width colon), on one line and with no turn
  label left in it (`speakers.without_turn_labels`: a label's colon becomes RATIO), so an
  answer cannot open an agent's
  turn nor a question a customer's. The pipeline's speaker scope then scores the
  customer's words alone, with no new rule. A form with no words is refused (question
  10: the rating is a number, never a signal). It comes alone: no `text`, no caller
  `metadata`, the `form` channel; `metadata` is `{"form": {"rating": r, "max_rating": m,
  "answers": k}}` (`k` the answers with words).
- **Where it arrives.** `communications_upload` takes `.eml` beside `.txt` (read whole
  only under 1 MiB, parsed off the event loop); `communications_extract` previews one
  (`ExtractOut.email`: sender, date, the reply's length, whether the subject is scored,
  attachments, the lines left out, whether it has a Message-ID; the sender, the date and
  a product the subject names fill the preview's fields); `communications_create` takes
  `CommunicationCreateIn` (`text` or `form`; `CommunicationIn` stays the batch record);
  `communications_list` takes `channel`; `CommunicationOut` shows `form_rating`,
  `form_max_rating`, `email_attachments` and `email_quoted_lines`, read from `metadata`
  for their channel only. A zip's `.eml` members and an inbox's loose `.eml` files
  (batched with loose `.txt` files) are staged as their extracted text and fields,
  never the MIME bytes, with the subject staged beside them (purged with the payload); a
  record the batch gives no product reads its product in the subject
  (`product_named_in`). Forms are not batch records in this slice.
- **Privacy.** A sender, a subject, a header or a body never reaches a log, an error
  message, an audit payload or a metric: refusals name the reason, inbox logs name a
  file by its key hash, and the ingest event carries ids and the channel.

## Consequences
- An email's quoted thread, its other headers and its attachments are never stored, so
  they cannot be scored, exported or leaked; a client's quoting style the rules do not
  know leaves its quote in the text (the agent's words then count as the customer's).
  The rules are English; localized attributions are a later slice's.
- Every `email` text, from any source, keeps its reply alone: a line a customer starts
  with `>`, or a `--` line, ends up dropped.
- A malformed `Date` is no reason to refuse (the event time falls back as for any text),
  but a `Date` before 1990, a stored header that is not UTF-8, a bad encoded word or an
  unknown charset refuses the message: no guess decides what was written.
- A sender's identity is the uploader's word: a forged `From` files a message under the
  address it names. Reading `Authentication-Results` would trust the receiving server's
  header, which the uploader can write too; it is a mailbox slice's (question 22).
- Text that CSS hides in an HTML-only message is scored with the rest.
- Labels in an email are kept visible but inert: "Agent∶" (RATIO) is what is stored and
  shown, so an export or a screen shows the colon the sender typed, near enough.
- The models were built on calls; how they do on emails and forms is measured in 4.9,
  not assumed. `pipeline.prepare` does not change.
- No migration: the channels existed, and `metadata` and `interaction_ref` keep their
  types.
