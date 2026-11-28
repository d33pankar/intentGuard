"""Guard set v2's Hindi opt-out rule (ADR-0037): every pattern with the requests it stops and
the near misses it must leave to the model, in romanized Hindi and in Devanagari.

A guard stops a customer without a model, so each family is held to what the customer
said: the explicit request stops, a question, a qualified wish ("abhi call mat karo"), a
request about someone else ("unko call mat karo"), a change of channel ("call mat karo,
whatsapp karo") or of number ("mera number hata do aur naya likh lo") does not. The lists are
reviewed by a Hindi speaker before v2 is the default (question 21)."""

from __future__ import annotations

import re
import time
import unicodedata
from re import _parser  # type: ignore[attr-defined]

import pytest

from intentguard.domain import guards_hindi
from intentguard.domain.guards import V1, V2
from intentguard.domain.text import normalize_text
from intentguard.scoring import pipeline

# ---- what stops -------------------------------------------------------------------------

STOPS: dict[str, list[str]] = {
    "dobara call mat karo": [
        "dobara call mat karo",
        "Dobara phone mat karna.",
        "Dubara fone mat karna",
        "phir se call mat karna",
        "mujhe dobara call mut kijiye",
        "aage se call mat kariyega",
        "ab se phone mat karein",
        "aage se calls mat karo",
        "dobara call mujhe mat karo",
        "dobara mujhe call mat karna",
        "aage se mujhe phone mat karo",
        "ab se please call mat karo",
        "dobara call mere number par mat karo",
        "kabhi bhi call mat karna",
        "call kabhi mat karna",
        "call kabhi bhi mat karo",
        "Customer: Dobara phone mat karna. Agent: Ji sir.",
        "Customer: Abhi busy hoon. Customer: Dobara call mat karna.",
    ],
    "call karna band": [
        "call karna band karo",
        "mujhe phone karna band kar do",
        "call karna bandh kardo",
        "call karna stop karo",
        "calls band karo",
        "ye calls band kar do",
        "calling band kar dijiye",
    ],
    "unsubscribe": [
        "unsubscribe kar do",
        "mujhe unsubscribe kijiye",
        "unsubscribe karo",
        "opt out kar do",
    ],
    "dnd": [
        "dnd mein daal do",
        "mujhe dnd me laga do",
        "mera number dnd par add kar do",
        "do not call list mein mera number daal do",
        "dnc mein daalo",
        "dnd activate kar do",
    ],
    "list mein mat rakho": [
        "mujhe list mein mat rakhna",
        "mera number list mein mat daalna",
        "mujhe is list mein mat rakho",
    ],
    "list se hata do": [
        "mujhe list se hata do",
        "Mujhe list se hata do.",
        "mujhko calling list se hatao",
        "mujhe aapki list se hata dijiye",
        "humein database se hata dijiyega",
        "mujhe apni list mein se hata do",
    ],
    "mera number hata do": [
        "mera number hata do",
        "mera number hatao",
        "mera number list se hata do",
        "mera naam list se mita do",
        "meri details delete kar do",
        "mera email remove kar do",
        "mera phone number hata dijiye",
        "mera number aapki list se hata dijiyega",
        "mera naam kaat do",
        "kya aap mera number hata sakte hain",
        "aapki list se mera naam hata do",
        "is list se mera number hata do",
        "mera number hatwa do",
    ],
    # Devanagari
    "दोबारा कॉल मत करो": [
        "दोबारा कॉल मत करो",
        "दोबारा फोन मत करना।",
        "दोबारा फ़ोन मत करना",
        "दुबारा फ़ोन मत करना",
        "फिर से कॉल मत करना",
        "मुझे दोबारा कॉल मुत कीजिए",
        "आगे से कॉल मत कीजिएगा",
        "अब से फोन मत करें",
        "आगे से कॉल्स मत करो",
        "दोबारा मुझे कॉल मत करना",
        "दोबारा कॉल मेरे नंबर पर मत करो",
        "कभी भी कॉल मत करना",
        "कॉल कभी मत करना",
        "कॉल कभी भी मत करो",
        "Customer: दोबारा फ़ोन मत करना। Agent: जी सर।",
    ],
    "कॉल करना बंद": [
        "कॉल करना बंद करो",
        "मुझे फोन करना बंद कर दो",
        "कॉल्स बंद करो",
        "ये कॉल्स बंद कर दो",
        "कॉलिंग बंद कर दीजिए",
    ],
    "अनसब्सक्राइब": ["अनसब्सक्राइब कर दो", "मुझे अनसब्सक्राइब कीजिए", "अनसब्सक्राइब करो"],
    "डीएनडी": [
        "डीएनडी में डाल दो",
        "मुझे डीएनडी में लगा दो",
        "मेरा नंबर डीएनडी पर ऐड कर दो",
        "डू नॉट कॉल लिस्ट में मेरा नंबर डाल दो",
        "डीएनडी एक्टिवेट कर दो",
    ],
    "लिस्ट में मत रखो": [
        "मुझे लिस्ट में मत रखना",
        "मेरा नंबर लिस्ट में मत डालना",
        "मुझे इस लिस्ट में मत रखो",
    ],
    "लिस्ट से हटा दो": [
        "मुझे लिस्ट से हटा दो",
        "मुझे लिस्ट से हटा दो।",
        "मुझको कॉलिंग लिस्ट से हटाओ",
        "मुझे आपकी लिस्ट से हटा दीजिए",
        "हमें डेटाबेस से हटा दीजिएगा",
        "मुझे अपनी लिस्ट में से हटा दो",
        "मुझे लिस्ट से हटाइए",
    ],
    "मेरा नंबर हटा दो": [
        "मेरा नंबर हटा दो",
        "मेरा नम्बर हटा दो",
        "मेरा नंबर हटाओ",
        "मेरा नंबर लिस्ट से हटा दो",
        "मेरा नाम लिस्ट से मिटा दो",
        "मेरी डिटेल्स डिलीट कर दो",
        "मेरा ईमेल रिमूव कर दो",
        "मेरा फोन नंबर हटा दीजिए",
        "मेरा नाम काट दो",
        "क्या आप मेरा नंबर हटा सकते हैं",
        "आपकी लिस्ट से मेरा नाम हटा दो",
        "मेरा नंबर हटाइए",
        "मेरा नंबर हटवा दो",
    ],
}

# ---- what is left to the model ----------------------------------------------------------

LEFT: dict[str, list[str]] = {
    "the reviewer's false stops": [
        "gaadi chala raha hoon, call mat karo",
        "kuch dino ke liye call mat karna",
        "मैं बिजी हूँ कॉल मत करो",
        "Abhi main busy hoon. Call mat karo. Shaam ko baat karte hain.",
        "Call mat karo. WhatsApp kar do.",
        "message karo, call mat karo",
        "call mat karo, whatsapp kar do na",
        "is number par call mat karo, doosre number par karo",
        "is card ke liye call mat karna, loan ke liye karna",
        "email mat bhejna, main branch aa jaunga",
        "aap meri details nikaliye, mera pehle se card hai",
        "mera number dnd se hata do",
        "agar offer accha nahi laga to mera number hata dena",
        "defaulter list se mera naam hata do",
        "maine kab kaha call mat karna?",
        "unsubscribe karne ke liye sms stop karein 1909 par",
    ],
    "the second review's false stops": [
        "phir kabhi baat karte hain, call mat karo",
        "फिर कभी बात करते हैं, कॉल मत करो",
        "aage se itna late call mat karna",
        "is week dobara call mat karna",
        "kabhi kabhi theek hai par itna call mat karo",
        "aaj se main bahar ja raha hoon, call mat karna",
        "haan bilkul chahiye, par call mat karo, main branch aa jaunga",
        "maine kabhi nahi kaha ki call mat karo",
        "roaming mein hoon, dobara call mat karna",
        "dobara is number par call mat karna, mobile pe karna",
        "usne kaha dobara call mat karna",
        "nominee se mera naam hata do",
        "incoming calls band kar do",
        # The language review's third round: a time, a place in the day or reported speech.
        "आगे से कॉल मत करना इस टाइम पे",
        "dobara call mat karna lunch mein",
        "class ke dauran dobara call mat karna",
        "main ye nahi keh raha ki dobara call mat karna",
        "aage se call mat karna aise achanak",
    ],
    "a marker that is none, or not directly before the refusal": [
        "kabhi call mat karna",
        "bilkul call mat karna",
        "never call mat karo",
        "always call mat karna",
        "aaj se call mat karna",
        "phir kabhi call mat karna",
        "hamesha ke liye call mat karna",
        "aage se kabhi call mat karna",
        "dobara mere number par call mat karo",
        "dobara aap call mat karna",
        "dobara hum se call mat karna",
        "कभी कॉल मत करना",
        "बिल्कुल कॉल मत करना",
        "आज से फोन मत करना",
        "फिर कभी कॉल मत करना",
        "हमेशा के लिए कॉल मत करना",
        "आगे से कभी कॉल मत करना",
        "दोबारा मेरे नंबर पर कॉल मत करो",
        "दोबारा आप कॉल मत करना",
    ],
    "how often or how long, not whether": [
        "dobara call mat karna itna",
        "dobara call mat karna itni baar",
        "dobara call mat karna itna late",
        "dobara call mat karna, jaldi mat karna",
        "is month dobara call mat karna",
        "kuch hafte dobara call mat karna",
        "dobara call mat karna is week",
        "दोबारा कॉल मत करना इतना",
        "दोबारा कॉल मत करना, इतनी बार",
        "इस हफ्ता दोबारा कॉल मत करना",
        "दोबारा कॉल मत करना लेट",
    ],
    "another number or device": [
        "dobara call mat karna is number par",
        "dobara call mat karna, mobile pe karna",
        "dobara call mat karo, landline par karo",
        "dobara us number par call mat karna",
        "दोबारा कॉल मत करना इस नंबर पर",
        "दोबारा कॉल मत करना, मोबाइल पर करना",
    ],
    "reported or denied speech": [
        "usne kaha dobara call mat karna",
        "unhone bola dobara phone mat karna",
        "maine kabhi nahi kaha ki dobara call mat karo",
        "wo kehte hain dobara call mat karna",
        "उसने कहा दोबारा कॉल मत करना",
        "उन्होंने बोला दोबारा फोन मत करना",
        "मैंने कभी नहीं कहा कि दोबारा कॉल मत करो",
    ],
    "a removal from something that is no contact list": [
        "nominee se mera naam hata do",
        "bank account se mera number hata do",
        "form se mera naam hata do",
        "aapki taraf se mera number hata do",
        "नॉमिनी से मेरा नाम हटा दो",
        "खाते से मेरा नंबर हटा दो",
    ],
    "a telecom setting is no refusal": [
        "incoming calls band kar do",
        "outgoing calls band karo",
        "international calls band kar do",
        "roaming calls band karo",
        "इनकमिंग कॉल्स बंद कर दो",
        "इंटरनेशनल कॉल्स बंद करो",
    ],
    "a bare refusal of calls is usually about now": [
        "call mat karo",
        "Call mat karo.",
        "mujhe call mat karna",
        "phone mat karna",
        "mujhe call mut kijiye",
        "call mat kariyega",
        "mere number par call mat karo",
        "कॉल मत करो",
        "मुझे कॉल मत करना",
        "फोन मत करना",
        "कॉल मत कीजिए",
    ],
    "it is no call that is refused or removed": [
        "dobara email mat bhejna",
        "dobara message mat karna",
        "aage se sms mat bhejo",
        "kabhi whatsapp mat karna",
        "calls nahi chahiye",
        "mujhe aapke calls nahi chahiye",
        "sms nahi chahiye",
        "sms band karo",
        "messages band kar do",
        "emails band karo",
        "message karna band karo",
        "sms bhejna band kijiye",
        "mujhe aapki list se nikal dijiye",
        "mera number nikal do",
        "meri details nikaaliye",
        "दोबारा ईमेल मत भेजना",
        "आगे से मैसेज मत करना",
        "कॉल नहीं चाहिए",
        "एसएमएस बंद करो",
        "मैसेज करना बंद करो",
        "मुझे लिस्ट से निकाल दीजिए",
        "मेरी डिटेल्स निकालिए",
    ],
    "it leaves a list that is not the speaker's own": [
        "defaulter list se mera naam hata do",
        "mera number dnd se hata do",
        "mujhe dnd list se hata do",
        "mera naam blacklist se hata do",
        "डिफॉल्टर लिस्ट से मेरा नाम हटा दो",
        "मेरा नंबर डीएनडी से हटा दो",
        "मुझे डीएनडी लिस्ट से हटा दो",
    ],
    "it asks or denies": [
        "maine kab kaha call mat karna?",
        "dobara call mat karna?",
        "kya aap mera number hata sakte hain?",
        "mujhe list se hata do?",
        "maine kab kaha ki dobara call mat karna",
        "kyun dobara call mat karna",
        "मैंने कब कहा दोबारा कॉल मत करना",
        "क्या दोबारा कॉल मत करना?",
        "क्यों दोबारा कॉल मत करूँ",
    ],
    "near misses (nothing refused)": [
        "call karo",
        "mujhe call karo",
        "call kar dena",
        "kal call karna",
        "list mein daal do",
        "mujhe list mein add karo",
        "number save kar lo",
        "mera number likh lo",
        "mat bhoolna call karna",
        "call karna mat bhoolna",
        "dobara mat bhoolna call karna",
        "mat karo",
        "mat",
        "mera number hata diya",
        "mera number hatana padega",
        "मेरा नंबर हटाना पड़ेगा",
        "mera number mat hatao",
        "mujhe list se mat hatana",
        "phone band karo",  # hang up the phone
        "dobara phone band karo",
        "call band ho gaya",
        "phone band hai",
        "call karna band nahi karna",
        "call back nahi chahiye",
        "mujhe offer nahi chahiye",
        "mujhe email chahiye",
        "unsubscribe kaise karte hain",
        "unsubscribe nahi karna",
        "dnd mein hai mera number",
        "mera number dnd mein laga hua hai",
        "mujhe list mein rakhna",
        "mera nambar sahi hai",
        "कॉल करो",
        "मुझे कॉल करो",
        "लिस्ट में डाल दो",
        "नंबर सेव कर लो",
        "मेरा नंबर सेव कर लो",
        "मत भूलना कॉल करना",
        "कॉल करना मत भूलना",
        "मत करो",
        "मेरा नंबर हटा दिया",
        "मेरा नंबर मत हटाओ",
        "फोन बंद करो",  # hang up the phone
        "फोन बंद है",
        "कॉल बैक नहीं चाहिए",
        "मुझे ऑफर नहीं चाहिए",
        "डीएनडी में है मेरा नंबर",
    ],
    "a time, a situation or a condition qualifies it": [
        "abhi dobara call mat karo",
        "abhi call mat karo, kal karna",
        "shaam ko call karna, abhi mat karo",
        "mujhe abhi call mat karo",
        "kal dobara call mat karna",
        "dobara subah phone mat karna",
        "sunday ko dobara phone mat karna",
        "raat ko dobara call mat karna",
        "office hours mein dobara call mat karo",
        "jab tak main na kahun dobara call mat karo",
        "agar zaroorat na ho to dobara call mat karna",
        "dobara baad mein call mat karna",
        "roz dobara call mat karo",
        "baar baar call mat karo",
        "aaj se call mat karna, kal bhi aaya tha",
        "is hafte dobara call mat karna",
        "5 baje ke baad dobara call mat karo",
        "dobara gaadi mein call mat karna",
        "dobara kuch dino ke liye call mat karna",
        "अभी दोबारा कॉल मत करो",
        "अभी कॉल मत करो, कल करना",
        "कल दोबारा फ़ोन मत करना",
        "दोबारा सुबह फोन मत करना",
        "रविवार को दोबारा फोन मत करना",
        "रात में दोबारा कॉल मत करना",
        "जब तक मैं न कहूँ दोबारा कॉल मत करो",
        "अगर ज़रूरत न हो तो दोबारा कॉल मत करना",
        "दोबारा बाद में कॉल मत करना",
        "रोज़ दोबारा कॉल मत करो",
        "बार बार दोबारा कॉल मत करो",
        "मैं बिजी हूँ दोबारा कॉल मत करो",
    ],
    "a qualifier in the same turn, in another sentence": [
        "Abhi main busy hoon. Dobara call mat karo. Shaam ko baat karte hain.",
        "Dobara call mat karo. Kal meeting hai.",
        "Kal meeting hai. Dobara phone mat karna",
        "Dobara phone mat karna\nShaam ko baat karte hain",
        "Customer: Dobara call mat karna. Abhi busy hoon.",
        "दोबारा कॉल मत करो। कल मीटिंग है।",
        "कल मीटिंग है। दोबारा कॉल मत करो।",
        "मुझे लिस्ट से हटा दो। कल बात करते हैं।",
    ],
    "it is about someone else": [
        "dobara unko call mat karo",
        "dobara usko phone mat karna",
        "dobara mere pati ko phone mat karna",
        "dobara mummy ko call mat karna",
        "dobara papa ko call mat karna",
        "meri wife ko dobara call mat karo",
        "dobara unhe call mat karna",
        "mere pati ka number hata do",
        "बच्चों को दोबारा कॉल मत करना",
        "मेरे पति को दोबारा फोन मत करना",
        "दोबारा उनको कॉल मत करो",
        "दोबारा पापा को कॉल मत करना",
        "दोबारा उन्हें फोन मत करना",
    ],
    "it asks for another channel": [
        "dobara call mat karo, whatsapp karo",
        "dobara call mat karo whatsapp pe baat karo",
        "dobara call mat karo, email bhej do",
        "whatsapp pe baat karo, dobara call mat karo",
        "dobara call mat karo lekin message bhej do",
        "dobara call mat karo, message kar do",
        "dobara message karo, call mat karo",
        "dobara call mat karo, whatsapp kar do na",
        "mera number hata do, whatsapp pe baat karo",
        "दोबारा कॉल मत करो, व्हाट्सएप करो",
        "दोबारा कॉल मत करो, ईमेल भेज दो",
        "दोबारा कॉल मत करो लेकिन मैसेज भेज दो",
        "व्हाट्सएप पर बात करो, दोबारा कॉल मत करो",
        "दोबारा मैसेज करो, कॉल मत करो",
    ],
    "it gives a number, a card or a list in exchange": [
        "mera number hata do aur naya number likh lo",
        "mera number hata do, doosra number add karo",
        "mujhe is list se hata do aur us list mein daal do",
        "mera purana number hata do, ye wala save kar lo",
        "mera number hata do, sahi number likh lo",
        "dobara is number par call mat karo, doosre number par karo",
        "dobara is card ke liye call mat karna, loan ke liye karna",
        "dobara call mat karo, doosre number par karo",
        "मेरा नंबर हटा दो और नया नंबर लिख लो",
        "मुझे इस लिस्ट से हटा दो और उस लिस्ट में डाल दो",
        "मेरा नंबर हटा दो, दूसरा नंबर सेव कर लो",
        "दोबारा इस नंबर पर कॉल मत करो, दूसरे नंबर पर करो",
        "मेरा नंबर हटा दो लेकिन ईमेल भेजते रहो",
    ],
    "a removal is conditional or timed too": [
        "agar offer accha nahi laga to mera number hata dena",
        "kal tak mera number hata do",
        "mujhe list se hata do jab tak main na kahun",
        "अगर ऑफर अच्छा न लगे तो मेरा नंबर हटा देना",
        "कल तक मुझे लिस्ट से हटा दो",
    ],
}

# What a qualifier does not undo: said of the future for good.
STOP_THROUGH = [
    "aage se call mat karna",
    "ab se phone mat karo",
    "kabhi bhi call mat karna",
    "phir se call mat karo",
    "call kabhi mat karna",
    "आगे से कॉल मत करना",
    "अब से फोन मत करो",
    "कभी भी कॉल मत करना",
    "फिर से कॉल मत करो",
    "कॉल कभी मत करना",
]
# A refusal of every channel named is no switch to one.
STOP_BOTH = [
    "dobara call ya message mat karo",
    "dobara call mat karo aur whatsapp bhi mat karo",
    "dobara phone ya sms mat karo",
    "kabhi bhi call ya sms mat karna",
    "aage se call aur message dono mat karna",
    "दोबारा कॉल या मैसेज मत करो",
    "दोबारा कॉल मत करो और व्हाट्सएप भी मत करो",
    "दोबारा कॉल और मैसेज दोनों मत करो",
]


def stops(text: str) -> bool:
    return V2.opt_out(text)


STOP_CASES = [(family, text) for family, texts in STOPS.items() for text in texts]
LEFT_CASES = [(family, text) for family, texts in LEFT.items() for text in texts]


@pytest.mark.parametrize(("family", "text"), STOP_CASES, ids=[t for _, t in STOP_CASES])
def test_an_explicit_request_stops(family: str, text: str) -> None:
    assert stops(text), family


@pytest.mark.parametrize(("family", "text"), LEFT_CASES, ids=[t for _, t in LEFT_CASES])
def test_what_is_not_an_unqualified_request_is_left_to_the_model(family: str, text: str) -> None:
    assert not stops(text), family


@pytest.mark.parametrize("text", STOP_THROUGH)
def test_a_request_for_the_future_is_no_qualified_one(text: str) -> None:
    assert stops(text)


@pytest.mark.parametrize("text", STOP_BOTH)
def test_refusing_every_channel_named_stops(text: str) -> None:
    assert stops(text)


def test_a_refusal_of_calls_needs_a_word_that_says_it_is_for_good() -> None:
    for bare, forever in (
        ("call mat karo", "dobara call mat karo"),
        ("phone mat karna", "aage se phone mat karna"),
        ("mujhe call mut kijiye", "mujhe dobara call mut kijiye"),
        ("call mat karna", "kabhi bhi call mat karna"),
        ("call mat karna", "call kabhi mat karna"),
        ("कॉल मत करो", "दोबारा कॉल मत करो"),
        ("फोन मत करना", "आगे से फोन मत करना"),
        ("कॉल मत करना", "कॉल कभी मत करना"),
    ):
        assert not stops(bare) and stops(forever)


def test_a_marker_stands_directly_before_the_refusal_with_one_particle_between() -> None:
    assert stops("dobara call mat karna")
    assert stops("dobara mujhe call mat karna")  # one particle
    assert stops("dobara bhi call mat karna")
    assert not stops("dobara hum se call mat karna")  # two words between
    assert not stops("dobara aap mujhe call mat karna")
    assert not stops("phir kabhi baat karte hain, call mat karo")  # the marker is elsewhere
    assert not stops("dobara baat karenge, call mat karna")
    assert stops("दोबारा मुझे कॉल मत करना")
    assert not stops("दोबारा आप कॉल मत करना")


def test_a_question_never_stops() -> None:
    assert stops("dobara call mat karna")
    assert not stops("dobara call mat karna?")
    assert stops("kya? dobara call mat karna.")  # a question is its own sentence
    assert not stops("dobara call mat karna. Kya aap sun rahe hain? Maine kab kaha?")  # kab


def test_v1_stops_none_of_them_and_v2_stops_what_v1_stopped() -> None:
    """Every request above is new: the English rule reads none of it. And where the English
    rule stops a text, v2 does too (v2 is v1 plus the Hindi rules)."""
    already = {text for _, text in STOP_CASES if V1.opt_out(text)}
    assert already == {"dnc mein daalo"}  # v1's `\bdnc\b` reads any mention of it
    for text in ("do not call me again", "Remove me from your list", "Unsubscribe me", "DNC"):
        assert V1.opt_out(text) and V2.opt_out(text)


def test_english_that_v1_stops_with_a_time_is_unchanged_in_v2() -> None:
    """The English rule has no qualifier: "don't call me now" stops, in v1 and in v2. The
    Hindi rule leaves "mujhe abhi call mat karo" to the model (ADR-0037 records the
    difference)."""
    assert V1.opt_out("Don't call me now") and V2.opt_out("Don't call me now")
    assert not V2.opt_out("mujhe abhi call mat karo")


def test_a_hindi_request_among_english_turns_stops_by_its_turn() -> None:
    text = (
        "Agent: Hello, is this a good time? Customer: Haan boliye. "
        "Agent: We have a new card. Customer: Dobara phone mat karna."
    )
    assert pipeline.prepare(text).scoped.startswith("Customer:")
    assert V2.opt_out(pipeline.prepare(text).scoped)
    agent_only = "Agent: Aap ko dobara phone mat karna. Customer: Theek hai."
    assert not V2.opt_out(pipeline.prepare(agent_only).scoped)  # the agent said it: not scored


def test_a_turn_is_read_whole_and_one_turn_does_not_qualify_another() -> None:
    """A qualifier anywhere in the customer's turn sends its request to the model, whatever
    the punctuation (a transcript may have none); another turn's words are another turn's."""
    one_turn = "Customer: Abhi main busy hoon dobara call mat karo shaam ko baat karte hain"
    two_turns = "Customer: Abhi main busy hoon. Customer: Dobara call mat karo."
    assert not stops(one_turn)
    assert stops(two_turns)
    assert not stops("Customer: Dobara call mat karo. Kal meeting hai. Customer: Theek hai.")
    assert not stops("Dobara call mat karo, abhi busy hoon")  # no label: the text is one turn
    assert stops("दोबारा कॉल मत करो")
    assert not stops("Customer: दोबारा कॉल मत करो और अभी मैं बिजी हूँ")


def test_a_sentence_is_what_a_stop_ends_and_a_question_is_its_own() -> None:
    assert stops("Kya aap sun rahe hain? Dobara call mat karna.")
    assert not stops("Dobara call mat karna. Kya aap sun rahe hain? Kab?")
    assert stops("दोबारा फोन मत करना।")
    assert not stops("दोबारा फोन मत करना।। क्यों?")


# ---- the two scripts ---------------------------------------------------------------------

NUKTA_FORMS = [
    "दोबारा फ़ोन मत करना",  # a nukta mark after फ: what `normalize_text` produces
    "दोबारा फ़ोन मत करना",  # the precomposed letter: NFKC decomposes it
    "दोबारा फोन मत करना",  # typed without the nukta
]


@pytest.mark.parametrize("text", NUKTA_FORMS)
def test_every_nukta_form_of_phone_stops(text: str) -> None:
    assert stops(text)
    assert stops(unicodedata.normalize("NFC", text))
    assert stops(unicodedata.normalize("NFKC", text))
    assert stops(normalize_text(text))


@pytest.mark.parametrize(
    "text",
    [
        "मुझे दोबारा कॉल मत करो",
        "मुझे दोबारा कॉल मत करो",  # the same letters with the vowel sign typed apart
        "दोबारा कॉल्स मत करो",
        "मेरा नंबर हटा दो",
        "मेरा नम्बर हटा दो",  # the virama: म, ्, ब
        "मेरा नंबर हटाइए",
        "दोबारा कॉल मत करें",
        "दोबारा कॉल मत करेँ",  # chandrabindu for anusvara
        "अब से कॉल मत करना",
    ],
)
def test_the_normalized_form_of_a_request_stops_as_typed(text: str) -> None:
    assert stops(text)
    assert stops(normalize_text(text))
    assert stops(unicodedata.normalize("NFC", text))


def test_a_devanagari_word_ends_where_the_next_begins_not_inside_a_vowel_sign() -> None:
    """`\\b` would end "कर" inside "करो" (the vowel sign is no word character): the rule
    uses its own boundary, so a longer word is no match."""
    assert stops("दोबारा कॉल मत करो")
    assert not stops("दोबारा कॉल मत करोड़")  # करोड़ (a crore), not करो
    assert not stops("दोबारा कॉल मत करता")
    assert not stops("मेरा नंबर हटाना पड़ेगा नहीं")  # a statement, whose words go on


@pytest.mark.parametrize(
    "romanized, devanagari",
    [
        ("dobara call mat karo", "दोबारा कॉल मत करो"),
        ("call mat karo", "कॉल मत करो"),
        ("dobara phone mat karna", "दोबारा फोन मत करना"),
        ("mujhe list se hata do", "मुझे लिस्ट से हटा दो"),
        ("mera number hata do", "मेरा नंबर हटा दो"),
        ("call karna band karo", "कॉल करना बंद करो"),
        ("dobara abhi call mat karo", "दोबारा अभी कॉल मत करो"),
        ("dobara unko call mat karo", "दोबारा उनको कॉल मत करो"),
        ("dobara call mat karo, whatsapp karo", "दोबारा कॉल मत करो, व्हाट्सएप करो"),
        ("defaulter list se mera naam hata do", "डिफॉल्टर लिस्ट से मेरा नाम हटा दो"),
    ],
)
def test_both_scripts_decide_alike(romanized: str, devanagari: str) -> None:
    assert stops(romanized) is stops(devanagari)


# ---- cost: one pass ----------------------------------------------------------------------

UNBOUNDED = {_parser.MAX_REPEAT, _parser.MIN_REPEAT}


def _unbounded(items: object) -> bool:
    """Whether a parsed pattern repeats something without a bound (a `*`, a `+`)."""
    for op, argument in items:  # type: ignore[attr-defined]
        if op in UNBOUNDED:
            _, high, sub = argument
            inside = high == _parser.MAXREPEAT or _unbounded(sub)
        elif op == _parser.SUBPATTERN:
            inside = _unbounded(argument[3])
        elif op == _parser.BRANCH:
            inside = any(_unbounded(branch) for branch in argument[1])
        elif op in (_parser.ASSERT, _parser.ASSERT_NOT):
            inside = _unbounded(argument[1])
        else:
            inside = False
        if inside:
            return True
    return False


def test_no_pattern_repeats_without_a_bound() -> None:
    """Every pattern is one pass: a repetition has a bound (`{0,2}`), so no pattern backs off
    over the text (a quadratic search is a request-path cost, ADR-0036)."""
    rules = [
        *guards_hindi.PERMANENT_PROHIBITIONS,
        *guards_hindi.PROHIBITIONS,
        *guards_hindi.REMOVALS,
        *guards_hindi.PERMANENT,
    ]
    assert len(rules) == 8  # two scripts of each of the four
    for rule in rules:
        assert not _unbounded(_parser.parse(rule.pattern)), rule.pattern[:80]


def test_the_check_finds_an_unbounded_pattern() -> None:
    assert _unbounded(_parser.parse(r"remove me from .*list"))
    assert _unbounded(_parser.parse(r"(?:call ya )*call"))
    assert not _unbounded(_parser.parse(r"(?:call ya ){0,3}call"))


def _took(text: str) -> float:
    """The best of two runs' CPU time of the guards over `text`."""
    best = float("inf")
    for _ in range(2):
        started = time.process_time()
        pipeline.needs_model(text, V2)
        best = min(best, time.process_time() - started)
    return best


ADVERSARIAL = [
    "call ya ",
    "call mat ",
    "mat mat mat ",
    "mujhe list se ",
    "mera number list se ",
    "is is is is list ",
    "call karna band ",
    "dobara call mat karo, abhi ",
    "कॉल या ",
    "मेरा नंबर ",
    "मुझे लिस्ट से ",
    "दोबारा कॉल मत करो। ",
]


@pytest.mark.parametrize("phrase", ADVERSARIAL)
def test_the_guards_cost_one_pass_at_200k_characters(phrase: str) -> None:
    """A text of nothing but a pattern's opening, so each search runs to the end. Quadratic
    work grows sixteenfold when the text grows fourfold; one pass, fourfold."""
    small = (phrase * (50_000 // len(phrase) + 1))[:50_000]
    cap = (phrase * (200_000 // len(phrase) + 1))[:200_000]

    assert _took(small) < 1.0
    assert _took(cap) / _took(small) < 8.0
    assert _took(cap) < 4.0


def test_a_text_of_many_sentences_costs_one_pass() -> None:
    sentence = "Customer: abhi call mat karo. "
    small, large = sentence * 2_000, sentence * 8_000

    assert _took(large) / _took(small) < 8.0
    assert not stops(large)
    assert stops(large + "Customer: dobara phone mat karna.")


def test_the_trigger_is_a_word_not_a_substring() -> None:
    """A text with none of these words, or none that starts one, is decided by one search.
    `\b` needs a Latin word, so the Devanagari half has its own boundary."""
    trigger = guards_hindi._TRIGGER
    for quiet in (
        "Yes, send me the brochure, I am interested.",
        "haan mujhe interest hai, bhej dijiye",
        "I need more information about the option and the format, matlab the fee",
        "material and bandwidth, the stopwatch and the removal team",
        "mujhe jaankari chahiye, matlab fees kitni hai",
        "मुझे जानकारी चाहिए, मतलब फीस कितनी है",
    ):
        assert trigger.search(quiet) is None, quiet
    for loud in (
        "call mat karo",
        "dobara call mat karo",
        "calls band karo",
        "unsubscribe kar do",
        "mera number hata do",
        "dnd mein daal do",
        "opt out kar do",
        "कॉल मत करो",
        "मेरा नंबर हटा दो",
        "कॉल बंद करो",
        "डीएनडी में डाल दो",
    ):
        assert trigger.search(loud) is not None, loud
    assert re.compile(trigger.pattern)  # it compiles by itself
