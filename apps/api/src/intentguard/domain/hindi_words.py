"""Word lists of guard set v2's Hindi rules (ADR-0037), in Latin and Devanagari script.

Every entry is lower case and NFKC, as the guards read a text (`domain.text.normalize_text`
decomposes the nukta letters, so "फ़" is "फ" and a nukta, whatever way a transcript typed
it). `_words` normalizes whatever is written here, so a list is read as it is typed.

These lists decide whether a customer is stopped. They were written without a Hindi
speaker, so guard set v2 is not the default until one has reviewed them (ADR-0037, the
plan's question 21): a word added here changes `GuardSet.rules_sha256`, hence every run key
that names `guards = "v2"`.
"""

from __future__ import annotations

import unicodedata


def _words(text: str) -> frozenset[str]:
    return frozenset(unicodedata.normalize("NFKC", word) for word in text.split())


# ---- bare replies: what a customer says that answers some question, not the offer ---------

BARE_LATIN = _words(
    """haan haa han ha haanji hanji ji jee nahi nahin nahee theek thik teek accha acha achha
    achchha namaste namaskar dhanyavad dhanyawad shukriya boliye bolo"""
)
BARE_DEVANAGARI = _words(
    """हाँ हां हा हाँजी हांजी जी नहीं नही नहिं ठीक अच्छा अछा हम्म ओके नमस्ते नमस्कार धन्यवाद
    शुक्रिया सर मैडम बोलिए बोलो"""
)
# How a Hindi reply addresses the agent ("nahi sir", "haan madam boliye"). English words, so they
# are bare only in a reply that is Hindi: "Thanks sir, send it" keeps its three words.
BARE_ADDRESS = _words("sir madam")
# The Latin words that make a reply Hindi for the bare-reply rule: the Hindi bare tokens that are
# no English word ("ha" and "han" are), and the marker words.
BARE_HINDI_DETECTORS = BARE_LATIN - _words("ha han haa")
BARE_TOKENS = BARE_LATIN | BARE_DEVANAGARI
# "theek hai", "accha hai", "ठीक है": a "hai" straight after a bare token is bare too. Alone, or
# after a substantive word ("mujhe interest hai"), it is a word like any other.
COPULA = _words("hai hain है हैं")
# A "no" that negates what follows is part of what the customer said ("mujhe nahi chahiye"): it
# counts as a word when a substantive word follows it, and is bare only before a bare one.
BARE_NEGATORS = _words("nahi nahin nahee नहीं नही नहिं")
# The words a Hindi reply is short by: it needs two substantive words, not three.
HINDI_MIN_SUBSTANTIVE_WORDS = 2

# ---- words that qualify or move a request: the sentence is left to the model ---------------
# "abhi call mat karo" asks not to be called now; "kal call mat karna" asks about tomorrow;
# "unko call mat karo" is about someone else. A guard that stops the customer needs the
# request unqualified, so a sentence holding any of these decides nothing.

QUALIFIER_LATIN = _words(
    """abhi abhee abi ab filhal filhaal kal parso parsoo aaj aj subah subha savere dopahar dophar
    dupahar shaam sham sandhya raat rat din baad pehle pahle phle tak jab jabtak tab tabtak der
    late jaldi week weeks month months hafta mahina roaming incoming outgoing international isd
    itna itni itne lunch dauran class achanak keh
    waqt wakt samay time baje ghante ghanta hafte haftey mahine roz rozana har baar somvar
    mangalvar budhvar guruvar shukravar shanivar ravivar itwar monday tuesday wednesday thursday
    friday saturday sunday weekend today tomorrow tonight morning evening night afternoon now
    later before after until till hours office working busy biji bizi bijy meeting driving
    travelling traveling trip chhutti holiday ghar gaadi gadi hospital shaadi
    liye kab kyun kyon kyu kaise kisne kaun kahan
    doosra doosre doosri dusra dusre dusri alag naya naye nayi new other
    agar agr warna varna yadi sirf only if unless siwa siva alawa ilawa bina bagair
    lekin magar parantu kintu but however balki instead badle jagah bajaye bajay
    kaha kahe kahi kehte kehta kehti kehna bola boli bole bolta bolti bataya batayi
    usne unhone isne inhone"""
)
QUALIFIER_DEVANAGARI = _words(
    """अभी अब फिलहाल कल परसों आज सुबह सवेरे दोपहर शाम रात दिन बाद पहले तक जब तब देर वक्त वक़्त समय
    बजे घंटे घण्टे हफ्ते हफ़्ते सप्ताह महीने रोज़ रोज हर बार सोमवार मंगलवार बुधवार गुरुवार
    बृहस्पतिवार शुक्रवार शनिवार रविवार इतवार छुट्टी ऑफिस ऑफ़िस दफ्तर दफ़्तर घर व्यस्त बिज़ी बिजी
    मीटिंग ड्राइविंग अगर यदि वरना सिर्फ़ सिर्फ केवल सिवा अलावा बिना बगैर बग़ैर लेकिन मगर परंतु
    किंतु बल्कि बजाय बदले जगह गाड़ी हॉस्पिटल शादी लिए कब क्यों क्यूँ कैसे किसने कौन कहाँ
    दूसरा दूसरी दूसरे अलग नया नई नये नए लेट जल्दी हफ्ता महीना वीक रोमिंग इतना इतनी इतने
    इनकमिंग आउटगोइंग इंटरनेशनल कहा कहते कहता कहती बोला बोली बताया बताई उसने उन्होंने इसने
    इन्होंने टाइम लंच दौरान क्लास अचानक कह"""
)
# Another person: "mere pati ko call mat karo" is no request to stop calling the customer.
THIRD_PARTY_LATIN = _words(
    """unko usko unhe unhen unhein inko isko inhe inhen inhein use unka unki unke uska uski uske
    inka iska pati patni biwi bivi wife husband papa pita mummy mama maa bhai behen bahan beta
    beti bacche bachche bachon parivar family dost friend boss malik manager"""
)
THIRD_PARTY_DEVANAGARI = _words(
    """उनको उसको इनको इसको उन्हें इन्हें उसे उनका उनकी उनके उसका उसकी उसके इनका इसका पति पत्नी बीवी
    पापा पिता मम्मी माँ मां भाई बहन बेटा बेटी बच्चे बच्चों परिवार दोस्त मालिक बॉस मैनेजर"""
)
QUALIFIERS = QUALIFIER_LATIN | QUALIFIER_DEVANAGARI | THIRD_PARTY_LATIN | THIRD_PARTY_DEVANAGARI
# "ko" marks the person addressed ("X ko call mat karo"): the customer's own ("mujh ko") is
# no qualifier, anyone else's is.
KO = _words("ko को")
SELF_BEFORE_KO = _words("mujh mere hum ham main मुझ मेरे हम मैं")

# A list a removal may name: the speaker's own contact list ("aapki list", "calling list", "is
# list"), or none ("mujhe list se hata do"). "defaulter list se mera naam hata do" asks to leave
# another list, and "mera number dnd se hata do" to leave the do-not-disturb register, whose
# meaning is the reverse: neither stops a customer.
LIST_NOUNS = _words(
    """list lists database register record records dnd dnc लिस्ट सूची डेटाबेस रजिस्टर रिकॉर्ड
    रिकॉर्ड्स डीएनडी डीएनसी"""
)
OWN_LIST_MARKERS = _words(
    """is iss isi ye yeh aapki aapke apni apne saari sari sabhi calling contact marketing mailing
    promotional call sms इस इसी यह ये आपकी आपके अपनी अपने सारी सभी कॉलिंग मार्केटिंग प्रमोशनल
    कांटेक्ट कॉन्टैक्ट एसएमएस"""
)
# Straight before a list noun, these make it the speaker's: "mujhe list", "mera number list".
BEFORE_OWN_LIST = _words(
    """mujhe mujhko hamein humein hume hamko humko mujh mere ko number nambar no naam name email
    mail id detail details data info mera meri apna apni hamara hamari hamare मेरा मेरी अपना अपनी
    हमारा हमारी हमारे मुझे मुझको हमें हमको मुझ मेरे को नंबर नम्बर नाम ईमेल मेल
    आईडी डिटेल डिटेल्स विवरण जानकारी डेटा"""
)

# "X se", where X is not a list the customer may leave: "nominee se mera naam hata do".
FROM_WORDS = _words("se से")
IN_WORDS = _words("mein me में मे")

# What a request that changes a record, not ends it, holds: "mera number hata do aur naya
# number likh lo" gives another number; "mujhe is list se hata do, us list mein daal do"
# moves the customer.
CHANGE_LATIN = _words(
    """naya nayi naye new doosra doosri doosre dusra dusri dusre alag badal badalna badlo change
    update likh likhna likho save add daal dal jod jodo replace sahi galat correct wrong instead
    badle jagah bajaye bajay lekin magar parantu kintu but however balki"""
)
CHANGE_DEVANAGARI = _words(
    """नया नई नये नए दूसरा दूसरी दूसरे अलग बदल बदलो बदलना अपडेट लिख लिखो लिखना सेव ऐड डाल डालो जोड़
    जोड़ो सही गलत ग़लत बजाय बदले जगह लेकिन मगर परंतु किंतु बल्कि"""
)
CHANGES = CHANGE_LATIN | CHANGE_DEVANAGARI

# ---- channel words, to tell "call mat karo" from "call mat karo, whatsapp karo" ----------

CONTACT_LATIN = _words(
    """call calls calling phone phones fone foon msg msgs message messages sms whatsapp email
    emails mail mails text texts"""
)
CONTACT_DEVANAGARI = _words(
    """कॉल कॉल्स कॉलें कॉलिंग कोल फोन फ़ोन मैसेज मेसेज मैसेजेस एसएमएस ईमेल इमेल मेल व्हाट्सएप
    व्हाट्सऐप व्हाट्सअप वॉट्सएप"""
)
CONTACT = CONTACT_LATIN | CONTACT_DEVANAGARI
# Words that follow a channel word without naming a channel: "phone number", "mere phone".
NOT_A_CHANNEL_AFTER = _words("number nambar no list lists database नंबर नम्बर लिस्ट डेटाबेस")
NOT_A_CHANNEL_BEFORE = _words(
    "mera mere meri apna apne apni hamara hamare hamari मेरा मेरे मेरी अपना अपने अपनी हमारा हमारे"
)
NEGATED_BEFORE = _words("not no never नहीं नॉट")
# "na" is left out: at the end of a request it is a tag ("whatsapp kar do na"), not a refusal.
NEGATORS = _words("mat mut nahi nahin nahee band bandh bund stop मत मुत नहीं नही बंद बन्द स्टॉप")
# What may stand between a channel word and the word that refuses it: a joiner, a pronoun, a
# postposition, a gerund ("call ya message mat karo", "call mere number par mat karo", "call karna
# band karo"). Anything else ("call karo", "message kar do") ends the reach: no refusal.
BETWEEN = (
    _words(
        """ya aur or and bhi kabhi dono donon phir mujhe mujhko mujh ko mere mera meri number
        nambar par pe per karna karne bhejna bhejne"""
    )
    | _words(
        """या और व भी कभी दोनों फिर मुझे मुझको मुझ को मेरे मेरा मेरी नंबर नम्बर पर पे करना करने
        भेजना भेजने"""
    )
    | CONTACT
)
# How far after a channel word its negation may stand ("call ya message mat karo").
NEGATION_REACH = 6

# ---- words that say the customer is Hindi-speaking, for the evidence card ------------------
# Distinct enough from English that two of them in one call mean it: the cues of
# `domain.signals` are English words, so a Hindi call's card shows none (ADR-0037).

HINDI_MARKERS = _words(
    """hai hain nahi nahin haan mujhe mujhko mera meri mere aap aapko aapka aapki kya kyun kyunki
    lekin magar toh bhi mein chahiye karo karna kijiye kariye bataiye dijiye abhi kal theek thik
    accha acha bahut bohot thoda kuch koi kisi sakta sakte sakti raha rahi rahe wala wali hoga
    hogi hoon hum humein humara unko usko paisa paise rupaye kitna kitne samajh pata lagta lagti
    shukriya dhanyavad namaste"""
)
