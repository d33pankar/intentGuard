"""The Hindi opt-out rule of guard set v2 (ADR-0037): romanized Hindi and Devanagari.

An opt-out guard decides without a model and stops a customer, so a pattern that is wrong is
a false stop. The rule is deliberately narrow, and it reads a customer's turn whole:

* a turn is what one `Customer:` label opens (a text with no label is one turn); a sentence
  is what `. ! ? … ।` ends. A request is found in one sentence, and the whole turn is read
  for what qualifies it, so an "abhi" or a "WhatsApp kar do" in the next sentence counts;
* a sentence that asks ends in "?" and never stops ("maine kab kaha call mat karna?");
* a refusal of calls (`PERMANENT_PROHIBITIONS`: "call mat karo", "phone mat karna") stops only
  with a word that says it is for good standing **directly before** it, at most one particle
  between: "dobara call mat karna", "aage se phone mat karna", "phir se call mat karo", "kabhi bhi
  call mat karna", or "kabhi" between the channel and "mat" ("call kabhi mat karna"). A marker
  anywhere else in the sentence is none ("phir kabhi baat karte hain, call mat karo" is "some
  other time"), and a bare "call mat karo" is usually about now ("gaadi chala raha hoon, call
  mat karo"), so both go to the model;
* `PROHIBITIONS` need no such word ("call karna band karo", "calls band karo", "unsubscribe kar
  do", "dnd mein daal do", "mujhe list mein mat rakhna") and `REMOVALS` ("mujhe list se hata do",
  "mera number hata do") stop only from the speaker's own contact list ("aapki list", "calling
  list", "is list", or no word: "mujhe list se hata do"), never from "defaulter list", "dnd" or
  "nominee se mera naam hata do": a removal that names where it comes from names a contact list;
* any of them is left to the model when its turn qualifies it: a time, a situation, a
  condition, a scope ("is card ke liye"), an alternative or another number ("doosre number
  par", "is number", "mobile pe"), how often and for how long, not whether ("itna", "is week",
  "late", "roaming", "incoming calls"), another person ("unko", "pati ko"), another channel asked
  for ("call mat karo, whatsapp kar do"), a question word ("kab", "kyun"), reported or denied
  speech ("usne kaha ...", "maine kabhi nahi kaha ki ..."); a removal also when it gives
  something in exchange ("naya number likh lo"). `hindi_words.QUALIFIERS` and `CHANGES` hold the
  lists.

Only calls are refused here: "email mat bhejna", "sms band karo" and "message nahi chahiye" are
not stops in v2. "nikalna" is not a removal either: "meri details nikaliye" asks to pull them up.

English's "don't call me now" stops, and this rule does not stop "mujhe abhi call mat karo"
(ADR-0037 records the difference).

Every pattern is searched in one pass: no unbounded repetition, so a text of 200,000
characters costs a pass per pattern (`tests/unit/test_guards_hindi.py`). Text arrives lower
case, NFKC and whitespace-collapsed (`GuardSet.opt_out`), so Devanagari is written with the
nukta as a mark and each pattern tolerates its absence.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from intentguard.domain import hindi_words as words
from intentguard.domain.speakers import TURN_RE

# Devanagari but its danda, double danda and abbreviation sign (U+0964, U+0965, U+0970):
# `\b` is no boundary there, since a vowel sign is no `\w`, so words end at these.
_WORD_CHARS = "\\w\u0900-\u0963\u0971-\u097f"
_TERMINATORS = ".!?\u0964\u0965\u2026"
_SENTENCE = re.compile(f"[^{_TERMINATORS}]+[{_TERMINATORS}]*")
_TOKEN = re.compile(f"[{_WORD_CHARS}]+")
# NUL is no character of a text the guards read (`normalize_text` drops controls), so it can
# stand for a turn label.
_TURN_BREAK = "\x00"

# ---- Latin -------------------------------------------------------------------------------

_CALL = r"(?:calls?|calling|phones?|fone|foon)"
_CONTACT = (
    r"(?:calls?|calling|phones?|fone|foon|msgs?|messages?|sms|whatsapp|e-?mails?|mails?|texts?)"
)
_KAR = (
    r"(?:kar(?:o|na|ein|en|e|iye|iyega|iyo)|kr(?:o|na|en|iye|iyega)|kij(?:iye|iyega|iyo|ie)"
    r"|kijie)"
)
_STOP = (
    r"(?:band|bandh|stop) (?:(?:kar )?(?:do|dijiye|dijiyega|dijie|dena|den)"
    rf"|kardo|krdo|kro|{_KAR})"
)
_SELF = r"(?:mujhe|mujhko|mujh ko|mere ko|hamein|humein|hume|hamko|humko)"
_MINE = (
    r"(?:mera|mere|meri|apna|apni|apne|hamara|hamari|hamare) (?:(?:phone|mobile|contact|cell) )?"
    r"(?:number|nambar|no|naam|name|e-?mail|mail|id|details?|data|records?|info)"
)
# The speaker's own contact list, and no other ("defaulter list", "dnd" are not it).
_OWN = (
    r"(?:is|iss|isi|ye|yeh|aapki|aap ki|aapke|apni|apne|saari|sari|sabhi|calling|contact"
    r"|marketing|mailing|promotional|call|sms)"
)
_LIST = r"(?:list|lists|database|data base)"
_FROM_LIST = rf"(?:{_OWN} ){{0,2}}{_LIST} (?:mein se|me se|se)"
_FROM_OWN_LIST = rf"(?:{_OWN} ){{1,2}}{_LIST} (?:mein se|me se|se)"
_IN_LIST = rf"(?:{_OWN} ){{0,2}}{_LIST} (?:mein|me)"
_REMOVE = (
    r"(?:(?:hata|mita|kaat)(?:o|iye|iyega|yiye)"
    r"|(?:hata|mita|kaat|delete|remove|erase) "
    r"(?:(?:kar )?(?:do|dijiye|dijiyega|dijie|dena|den)|kardo|krdo|karo|kro|kijiye|kijiyega"
    r"|kariye|kariyega|sakte (?:hain|ho)|sakti (?:hain|ho))"
    r"|(?:hatwa|hatva|mitwa)(?:o|iye|iyega| do| dijiye| dena))"
)
_DND = r"(?:dnd|dnc|do not disturb|do not call)"


def _latin(*alternatives: str) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(alternatives) + r")\b")


# ---- Devanagari --------------------------------------------------------------------------

_D_CALL = "(?:कॉल्स|कॉलें|कॉलिंग|कॉल|कोल|कौल|फ\u093c?ोन)"
_D_CONTACT = (
    "(?:कॉल्स|कॉलें|कॉलिंग|कॉल|कोल|कौल|फ\u093c?ोन|मैसेजेस|मैसेज|मेसेज|एसएमएस|एस एम एस|ईमेल|इमेल"
    "|मेल|व्हाट्सएप|व्हाट्सऐप|व्हाट्सअप|वॉट्सएप)"
)
_D_MAT = "(?:मत|मुत)"
_D_KAR = "(?:कर(?:ो|ना|ें|ेँ|े|िए|िये|ियो|िएगा|ियेगा)|कीजिए|कीजिये|कीजिएगा|कीजियेगा|कीजियो)"
_D_GIVE = "(?:(?:कर )?(?:दो|दीजिए|दीजिये|दीजिएगा|दीजियेगा|देना|दें)|करो|कीजिए|कीजिये|कीजिएगा)"
_D_STOP = f"(?:बंद|बन्द|स्टॉप) (?:{_D_GIVE}|{_D_KAR})"
_D_SELF = "(?:मुझे|मुझको|मुझ को|मेरे को|हमें|हमको)"
_D_NUMBER = "(?:न(?:ं|म्)बर|नाम|ईमेल|मेल|आईडी|डिटेल्स?|विवरण|जानकारी|डेटा|रिकॉर्ड)"
_D_MINE = (
    "(?:मेरा|मेरे|मेरी|अपना|अपनी|अपने|हमारा|हमारी|हमारे) "
    f"(?:(?:फ\u093c?ोन|मोबाइल|संपर्क|कॉन्टैक्ट|कांटेक्ट) )?{_D_NUMBER}"
)
_D_OWN = "(?:इस|इसी|यह|ये|आपकी|आपके|अपनी|अपने|सारी|सभी|कॉलिंग|मार्केटिंग|प्रमोशनल|कांटेक्ट|कॉन्टैक्ट|एसएमएस)"
_D_LIST = "(?:लिस्ट|सूची|डेटाबेस)"
_D_FROM_LIST = f"(?:{_D_OWN} ){{0,2}}{_D_LIST} (?:में से|मे से|से)"
_D_FROM_OWN_LIST = f"(?:{_D_OWN} ){{1,2}}{_D_LIST} (?:में से|मे से|से)"
_D_IN_LIST = f"(?:{_D_OWN} ){{0,2}}{_D_LIST} (?:में|मे)"
_D_REMOVE = (
    "(?:(?:हटा|मिटा|काट)(?:ो|ओ|िए|िये|िएगा|ियेगा|इए|इये|इएगा|इयेगा|एं|एँ)"
    f"|(?:हटा|मिटा|काट|डिलीट|रिमूव) (?:{_D_GIVE}|सकते (?:हैं|हो)|सकती (?:हैं|हो))"
    "|(?:हटवा|मिटवा)(?:ो|ओ|िए|िये|इए|इये| दो| दीजिए| दीजिये| देना))"
)
_D_DND = "(?:डीएनडी|डीएनसी|डू नॉट डिस्टर्ब|डू नॉट कॉल)"


def _devanagari(*alternatives: str) -> re.Pattern[str]:
    return re.compile(f"(?<![{_WORD_CHARS}])(?:" + "|".join(alternatives) + f")(?![{_WORD_CHARS}])")


# A refusal of calls: it stops only with a word that says it is for good directly before it
# (`_PERM`, at most one particle between), or "kabhi" between the channel and "mat". The word is
# part of the pattern, not a word somewhere in the sentence.
_PERM = r"(?:dobara|dubara|dobaara|phir se|fir se|phirse|firse|aage se|ab se|kabhi bhi)"
_PARTICLE = r"(?:mujhe|mujhko|mujh ko|hamein|humein|bhi|kripya|please|plz)"
_REFUSED = (
    rf"(?: (?:ya|aur|or|and|ya phir) {_CONTACT}){{0,2}}"
    r"(?: (?:mujhe|mujhko|mujh ko|mere number (?:par|pe|per)))?(?: (?:bhi|dono|donon))?"
)
_D_PERM = "(?:दोबारा|दुबारा|फिर से|आगे से|अब से|कभी भी)"
_D_PARTICLE = "(?:मुझे|मुझको|मुझ को|हमें|भी|कृपया|प्लीज)"
_D_REFUSED = (
    f"(?: (?:या|और|व) {_D_CONTACT}){{0,2}}"
    "(?: (?:मुझे|मुझको|मुझ को|मेरे न(?:ं|म्)बर (?:पर|पे)))?(?: (?:भी|दोनों))?"
)
PERMANENT_PROHIBITIONS: tuple[re.Pattern[str], ...] = (
    _latin(
        # "dobara phone mat karna", "aage se mujhe call mat karo", "kabhi bhi call ya sms mat karo"
        rf"{_PERM}(?: {_PARTICLE})? {_CALL}{_REFUSED} (?:mat|mut) {_KAR}",
        # "call kabhi mat karna", "call kabhi bhi mat karo"
        rf"{_CALL}{_REFUSED} (?:kabhi bhi|kabhi) (?:mat|mut) {_KAR}",
    ),
    _devanagari(
        # "दोबारा फ़ोन मत करना", "आगे से कॉल मत करो"
        f"{_D_PERM}(?: {_D_PARTICLE})? {_D_CALL}{_D_REFUSED} {_D_MAT} {_D_KAR}",
        # "कॉल कभी मत करना"
        f"{_D_CALL}{_D_REFUSED} (?:कभी भी|कभी) {_D_MAT} {_D_KAR}",
    ),
)

# What stops a customer unless its turn qualifies it.
PROHIBITIONS: tuple[re.Pattern[str], ...] = (
    _latin(
        # "call karna band karo", "calls band kar do"
        rf"{_CALL} (?:karna|karne|karte rehna|karte rehne) {_STOP}",
        rf"(?:calls|calling) {_STOP}",
        # "unsubscribe kar do", "opt out kar do"
        r"unsubscribe (?:(?:kar )?(?:do|dijiye|dijiyega|dijie|dena|den)|kardo|karo|kijiye"
        r"|kijiyega|kariye|kariyega)",
        r"opt(?:-| )?out (?:kar|kr) (?:do|dijiye|dijiyega|dena)",
        # "dnd mein daal do", "do not call list mein mera number daal do", "dnd activate kar do"
        rf"{_DND}(?: (?:list|registry|register))? (?:mein|me|par|pe|per)"
        r"(?: (?:mera number|mujhe|mera naam|mere number ko))?"
        r" (?:daal|dal|laga|laagao|add|rakh|likh)"
        r"(?:o|iye|iyega|(?: (?:kar )?(?:do|dijiye|dijiyega|dena|den)))",
        rf"{_DND} (?:activate|enable) (?:kar|kr) (?:do|dijiye|dijiyega|dena|den)",
        # "mujhe list mein mat rakhna"
        rf"(?:{_SELF}|{_MINE}) {_IN_LIST} (?:mat|mut) (?:rakh|daal|dal)(?:o|na|iye|iyega)",
    ),
    _devanagari(
        # "कॉल करना बंद करो", "कॉल्स बंद कर दो"
        f"{_D_CALL} (?:करना|करने) {_D_STOP}",
        f"(?:कॉल्स|कॉलें|कॉलिंग) {_D_STOP}",
        # "अनसब्सक्राइब कर दो"
        f"(?:अनसब्सक्राइब|अनसबस्क्राइब) (?:{_D_GIVE}|{_D_KAR})",
        # "डीएनडी में डाल दो", "डीएनडी एक्टिवेट कर दो"
        f"{_D_DND}(?: (?:लिस्ट|रजिस्ट्री|रजिस्टर))? (?:में|मे|पर)"
        f"(?: (?:मेरा नंबर|मुझे|मेरा नाम))? (?:डाल|लगा|रख|ऐड|लिख)(?:ो|िए|िये|िएगा| (?:{_D_GIVE}))",
        f"{_D_DND} (?:एक्टिवेट|इनेबल) (?:{_D_GIVE}|{_D_KAR})",
        # "मुझे लिस्ट में मत रखना"
        f"(?:{_D_SELF}|{_D_MINE}) {_D_IN_LIST} {_D_MAT} (?:रख|डाल)(?:ो|ना|िए|िये|िएगा)",
    ),
)

# What stops a customer unless its turn qualifies it or gives something in exchange.
REMOVALS: tuple[re.Pattern[str], ...] = (
    _latin(
        # "mujhe list se hata do", "mujhe aapki list mein se hata dijiye"
        rf"{_SELF} {_FROM_LIST} {_REMOVE}",
        # "mera number hata do", "mera number list se hata do", "meri details delete kar do"
        rf"{_MINE}(?: {_FROM_LIST})? {_REMOVE}",
        # "aapki list se mera naam hata do": a list of the speaker's own is named
        rf"{_FROM_OWN_LIST} {_MINE} {_REMOVE}",
    ),
    _devanagari(
        # "मुझे लिस्ट से हटा दो"
        f"{_D_SELF} {_D_FROM_LIST} {_D_REMOVE}",
        # "मेरा नंबर हटा दो", "मेरा नंबर लिस्ट से हटा दीजिए"
        f"{_D_MINE}(?: {_D_FROM_LIST})? {_D_REMOVE}",
        # "आपकी लिस्ट से मेरा नाम हटा दो"
        f"{_D_FROM_OWN_LIST} {_D_MINE} {_D_REMOVE}",
    ),
)

# Said of the future for good: no qualifier, so each is taken out of the turn before its words are
# read ("ab se call mat karna": "ab" alone would be "now"). They are the markers of
# `PERMANENT_PROHIBITIONS`, and only those: "kabhi" alone, "bilkul", "never", "always", "hamesha",
# "aaj se" and "phir kabhi" say nothing of the future for good ("phir kabhi baat karte hain").
PERMANENT: tuple[re.Pattern[str], ...] = (
    _latin(_PERM),
    _devanagari(_D_PERM),
)

# Scope that is not a word of its own: "is number par", "us card ke liye" name the one thing the
# request is about, and "mobile pe" another device ("is number par call mat karna, mobile pe
# karna"). Read in the whole turn, as the qualifier words are.
_THIS = r"(?:is|iss|us|uss|ye|yeh|wo|woh)"
QUALIFYING_PHRASES: tuple[re.Pattern[str], ...] = (
    _latin(
        rf"{_THIS} (?:number|nambar|phone|mobile|sim|card|loan|account)",
        r"(?:mobile|landline|sim|device|laptop|tablet) (?:pe|par|per)",
    ),
    _devanagari(
        "(?:इस|उस|ये|यह|वो|वह) (?:न(?:ं|म्)बर|फ\u093c?ोन|मोबाइल|सिम|कार्ड|लोन|अकाउंट)",
        "(?:मोबाइल|लैंडलाइन|सिम|डिवाइस|लैपटॉप) (?:पे|पर)",
    ),
)

# A word that gives a request away as a trigger of the rules above: a text without one of
# these, as a word or at the start of one, is decided with one search. (`\b` and Devanagari
# have no boundary in common, so each script has its own.)
_TRIGGER = re.compile(
    r"\b(?:mat|mut|band|bandh|stop)\b"
    r"|\b(?:hata|hatw|hatv|mita|mitw|kaat|delete|remove|erase|unsubscribe|dnd|dnc)"
    r"|\bopt(?:-| )?out\b|\bdo not\b"
    f"|(?<![{_WORD_CHARS}])(?:मत|मुत|बंद|बन्द|स्टॉप)(?![{_WORD_CHARS}])"
    f"|(?<![{_WORD_CHARS}])(?:हटा|हटव|मिटा|मिटव|काट|डिलीट|रिमूव|अनसब|डीएन|डू नॉट)"
)


def _turns(lowered: str) -> list[str]:
    """The customer's turns of a text: what each turn label opens, or the whole text."""
    return TURN_RE.sub(_TURN_BREAK, lowered).split(_TURN_BREAK)


def _without_permanent(turn: str) -> str:
    for rule in PERMANENT:
        turn = rule.sub(" ", turn)
    return turn


def _addressed_to_another(tokens: Sequence[str]) -> bool:
    """A "ko" that marks someone but the customer ("papa ko call mat karo")."""
    return any(
        token in words.KO and (i == 0 or tokens[i - 1] not in words.SELF_BEFORE_KO)
        for i, token in enumerate(tokens)
    )


def _refused(tokens: Sequence[str], at: int) -> bool:
    """Whether the channel word at `at` is refused: a negator within reach, with only a
    joiner, a pronoun, a postposition, a gerund or another channel word between."""
    for token in tokens[at + 1 : at + 1 + words.NEGATION_REACH]:
        if token in words.NEGATORS:
            return True
        if token not in words.BETWEEN:
            return False
    return False


def _asks_another_channel(tokens: Sequence[str]) -> bool:
    """A channel word that is not refused: "call mat karo, whatsapp kar do" asks for another
    channel, "call ya message mat karo" refuses both, "message karo, call mat karo" refuses
    one and asks for the other."""
    for i, token in enumerate(tokens):
        if token not in words.CONTACT:
            continue
        if i and tokens[i - 1] in words.NOT_A_CHANNEL_BEFORE | words.NEGATED_BEFORE:
            continue  # "mere phone par": the device; "do not call list": refused already
        if i + 1 < len(tokens) and tokens[i + 1] in words.NOT_A_CHANNEL_AFTER:
            continue  # "phone number", "email list"
        if not _refused(tokens, i):
            return True
    return False


def _qualified(tokens: Sequence[str]) -> bool:
    return (
        any(token in words.QUALIFIERS for token in tokens)
        or _addressed_to_another(tokens)
        or _asks_another_channel(tokens)
    )


def _exchanged(tokens: Sequence[str]) -> bool:
    return any(token in words.CHANGES for token in tokens)


def _holds(rules: Sequence[re.Pattern[str]], sentence: str) -> bool:
    return any(rule.search(sentence) for rule in rules)


def _foreign_source(sentence: str) -> bool:
    """Whether a removal names where it comes from, and that is no contact list of the
    speaker's: "X se" (or "X mein se") with X no list noun ("nominee se mera naam hata do"), or a
    list noun that follows neither an "aapki", "calling", "is" nor a "mujhe", "mera number"
    ("defaulter list", "dnd"). A removal that names no source ("mera number hata do") is none."""
    tokens = _TOKEN.findall(_without_permanent(sentence))
    for i, token in enumerate(tokens):
        if token in words.FROM_WORDS:
            at = i - 1 - (i > 0 and tokens[i - 1] in words.IN_WORDS)
            if at < 0 or tokens[at] not in words.LIST_NOUNS:
                return True
        if token not in words.LIST_NOUNS:
            continue
        before = tokens[i - 1] if i else ""
        owned = before in words.OWN_LIST_MARKERS or before in words.BEFORE_OWN_LIST
        owned = owned or (before == "ki" and i > 1 and tokens[i - 2] == "aap")
        if not owned:
            return True
    return False


def _request(sentence: str) -> str:
    """What a sentence asks, if it stops: `prohibition`, `removal`, or ``."""
    if _holds(REMOVALS, sentence) and not _foreign_source(sentence):
        return "removal"
    if _holds(PROHIBITIONS, sentence) or _holds(PERMANENT_PROHIBITIONS, sentence):
        return "prohibition"
    return ""


def _turn_stops(turn: str) -> bool:
    """The requests of a turn's sentences (a question asks nothing), read against the whole
    turn: one qualifier anywhere in it, or what a removal gives in exchange, leaves its
    requests to the model."""
    asked: list[str] = []
    for found in _SENTENCE.findall(turn):
        sentence = found.rstrip(_TERMINATORS).strip()
        if "?" in found[len(found.rstrip(_TERMINATORS)) :]:
            continue
        if kind := _request(sentence):
            asked.append(kind)
    if not asked:
        return False
    stripped = _without_permanent(turn)
    tokens = _TOKEN.findall(stripped)
    if _qualified(tokens) or _holds(QUALIFYING_PHRASES, stripped):
        return False
    return "prohibition" in asked or not _exchanged(tokens)


def hindi_opt_out(lowered: str) -> bool:
    """Whether the text, lower case and whitespace-collapsed, holds a Hindi request to stop
    (module docstring)."""
    if _TRIGGER.search(lowered) is None:
        return False
    return any(_turn_stops(turn) for turn in _turns(lowered))


def definition() -> dict[str, object]:
    """What decides this rule, for the guard set's definition and its hash: the patterns,
    and every list a turn is read against."""
    return {
        "permanent_prohibitions": [rule.pattern for rule in PERMANENT_PROHIBITIONS],
        "prohibitions": [rule.pattern for rule in PROHIBITIONS],
        "removals": [rule.pattern for rule in REMOVALS],
        "permanent": [rule.pattern for rule in PERMANENT],
        "qualifying_phrases": [rule.pattern for rule in QUALIFYING_PHRASES],
        "from_words": sorted(words.FROM_WORDS),
        "in_words": sorted(words.IN_WORDS),
        "trigger": _TRIGGER.pattern,
        "sentence": _SENTENCE.pattern,
        "turns": "split at a turn label (speakers.TURN_RE); a qualifier anywhere in a turn counts",
        "qualifiers": sorted(words.QUALIFIERS),
        "ko": sorted(words.KO),
        "self_before_ko": sorted(words.SELF_BEFORE_KO),
        "changes": sorted(words.CHANGES),
        "list_nouns": sorted(words.LIST_NOUNS),
        "own_list_markers": sorted(words.OWN_LIST_MARKERS),
        "before_own_list": sorted(words.BEFORE_OWN_LIST),
        "channels": sorted(words.CONTACT),
        "between": sorted(words.BETWEEN),
        "not_a_channel_after": sorted(words.NOT_A_CHANNEL_AFTER),
        "not_a_channel_before": sorted(words.NOT_A_CHANNEL_BEFORE),
        "negated_before": sorted(words.NEGATED_BEFORE),
        "negators": sorted(words.NEGATORS),
        "negation_reach": words.NEGATION_REACH,
    }


def looks_hindi(text: str, *, markers: int = 2) -> bool:
    """Whether a text is Hindi or code-mixed Hindi: any Devanagari letter, or `markers`
    distinct romanized Hindi marker words. The evidence card reads it with two (it hides the
    English cue lists); the bare-reply rule with one (a Hindi reply is short by a word)."""
    if re.search("[\u0904-\u0939\u0958-\u0961\u0971-\u097f]", text):
        return True
    found = {token for token in _TOKEN.findall(text.lower()) if token in words.HINDI_MARKERS}
    return len(found) >= markers
