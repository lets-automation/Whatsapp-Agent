import re

from app.models import Language

# Common words that tell typed-in-English-letters Gujarati and Hindi apart.
_ROMAN = {
    "gu": "mane mara maru tame tamari batavo batao joiye joie che chhe sudhi mate ketla ketlu ketli"
    " shu su nathi aapo apo moklo biju bija kem hajar thase malse male karvu levu levi levo",
    "hi": "mujhe mera meri aap aapke dikhao dikhaye chahiye chaiye hai hain kya kitna kitne kitni"
    " tak ka ki ke liye bhejo batao milega milegi karna karo nahi haan aur koi hoga",
    "en": "the is are can do does you your what which show have want how i my please any would with"
    " need of and a an under this that it for in on tell give send",
}
_ROMAN = {language: set(found.split()) for language, found in _ROMAN.items()}


def typed_language(text: str) -> Language | None:
    """The language when the words make it clear, else None ("ok", "2 carat")."""
    if re.search(r"[\u0900-\u097f\u0a80-\u0aff]", text):
        return None  # the script itself decides
    said = re.findall(r"[a-z]+", text.casefold())
    hits = {language: sum(w in found for w in said) for language, found in _ROMAN.items()}
    best = max(hits, key=hits.get)
    clear = all(hits[best] > n for language, n in hits.items() if language != best)
    return best if clear and hits[best] >= 2 else None


def language_of(text: str, previous: str = "en") -> Language:
    lower = text.casefold()
    if re.search(r"[\u0a80-\u0aff]", text) or re.search(r"\bgujarati\b", lower):
        return "gu"
    if re.search(r"[\u0900-\u097f]", text) or re.search(r"\bhindi\b", lower):
        return "hi"
    if re.search(r"\benglish\b", lower):
        return "en"
    if typed := typed_language(text):
        return typed
    return previous if previous in {"en", "hi", "gu"} else "en"


def sure_language(text: str) -> Language | None:
    """The language of this message alone, or None when only the chat so far can tell."""
    found = {language_of(text, previous) for previous in ("en", "hi", "gu")}
    return found.pop() if len(found) == 1 else None


def control_intent(text: str) -> str | None:
    t = " ".join(text.casefold().strip().split()).strip(".!?।")
    if t == "demo":
        return "demo"
    if t in {
        "stop",
        "unsubscribe",
        "बंद",
        "रुको",
        "બંધ",
        "બંધ કરો",
        "band karo",
        "bas karo",
    } or re.search(
        r"\b(stop (?:the |this )?(?:bot|demo|messages|messaging|automation)|stop messaging me|do not (?:message|contact) me|don't (?:message|contact) me)\b|बंद (?:करो|करें)|મેસેજ બંધ|ડેમો બંધ",
        t,
    ):
        return "stop"
    if t in {"human", "agent", "person", "insaan", "मानव", "इंसान", "માણસ"} or re.search(
        r"\b(?:speak|talk|chat|connect)(?: me)? (?:to|with) (?:a |an |the |your )?(?:human|person|owner|team|representative|vraj)\b|इंसान से|व्यक्ति से|टीम से बात|માણસ સાથે|વ્યક્તિ સાથે|ટીમ સાથે વાત|insaan se baat",
        t,
    ):
        return "human"
    return None


def asks_price(text: str) -> bool:
    return bool(
        re.search(
            r"\b(prices?|pricing|costs?|quotes?|quotations?|discounts?|charges|rates?|budget|how much (?:is|are|does|do|for))\b|कितन[ाी]|कीमत|दाम|खर्च|ભાવ|કિંમત|ખર્ચ|ketla|kimat",
            text,
            re.I,
        )
    )


def asks_person(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:person|human|agent|team|someone|staff|owner|manager|call|baat|vaat)\b|बात|વાત",
            text,
            re.I,
        )
    )


def asks_photo(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:photos?|pics?|pictures?|images?|foto)\b|फोटो|फ़ोटो|तस्वीर|ફોટો|ફોટા", text, re.I
        )
    )


def is_greeting(text: str) -> bool:
    """Only a greeting, nothing else: "Hello", "hii", "good morning", "namaste ji"."""
    return bool(
        re.fullmatch(
            r"\W*(?:h+i+|he+y+|hel+o+|namaste|namaskar|kem cho|good (?:morning|afternoon|evening)"
            r"|jai shree krishna|नमस्ते|नमस्कार|નમસ્તે|નમસ્કાર|કેમ છો)"
            r"(?: (?:ji|sir|madam|there|team|जी|જી))?\W*",
            text or "",
            re.I,
        )
    )


def asks_list(text: str) -> bool:
    """ "Can you provide a list", "what options do you have", "show me your collection"."""
    return bool(
        re.search(
            r"\b(?:list|options?|catalog(?:ue)?|collections?|designs?|varieties|stock|inventory)\b"
            r"|\bwhat (?:all )?(?:do|have) you (?:have|got|sell)\b|\bshow me (?:some|all|your|what)\b"
            r"|\b(?:whatever|anything) (?:you like|is fine|works)\b"
            r"|सूची|लिस्ट|विकल्प|કલેક્શન|લિસ્ટ|યાદી|વિકલ્પ",
            text,
            re.I,
        )
    )


NEGOTIATION = re.compile(
    r"\b\d{1,2}\s?(?:%|percent)\s?(?:less|off|kam|discount)\b|\b(?:discounts?|negotiat\w*|bargain\w*|(?:best|last|final|lowest|special) (?:price|rate|deal)"
    r"|(?:price|rate|cost)s?(?: \w+){0,2} (?:flexible|negotiable)|flexible (?:on|in|with) (?:the |your )?(?:price|rate)s?"
    r"|rap(?:aport)? (?:discount|minus|less|back)|(?:below|under|minus) rap(?:aport)?"
    r"|(?:reduce|lower|cut|drop) (?:the |your |this )?(?:price|rate|cost)|close (?:the |this )?deal"
    r"|(?:kam|kum) (?:karo|kar do|kijiye|karoge|hoga)|ochh?u kar\w*"
    r"|(?:i want to|i'd like to|i would like to|i'll|i will) (?:buy|purchase|order|take) (?:it|this|that|one|both|these|them))\b"
    r"|डिस्काउंट|छूट|कम (?:कर|हो)|मोलभाव|ડિસ્કાઉન્ટ|ઓછ[ુાી]\S* (?:કર|થ)",
    re.I,
)


def asks_negotiation(text: str) -> bool:
    return bool(NEGOTIATION.search(text))


_AMOUNT = (
    r"(?:₹|rs\.?|inr)?\s*\d[\d,.]*\s*(?:lakhs?|lacs?|crores?|cr|k|thousand|लाख|हज़ार|हजार|લાખ|હજાર)?"
)
BUDGET = re.compile(
    r"(?:\bbudget\b|बजट|બજેટ)\D{0,15}?(" + _AMOUNT + r")(?![\w])"
    r"|\b(?:under|below|within|up ?to|less than|max(?:imum)?)\s+("
    + _AMOUNT
    + r")(?!\s*(?:ct|carat|g\b|gm|inch))(?![\w])",
    re.I,
)
_UNITS = {
    "k": 1e3,
    "thousand": 1e3,
    "हज़ार": 1e3,
    "हजार": 1e3,
    "હજાર": 1e3,
    "l": 1e5,
    "लाख": 1e5,
    "લાખ": 1e5,
    "c": 1e7,
}


def stated_name(text: str) -> str | None:
    """The name in "my name is Meera Shah, can I come tomorrow?" (never guessed from "I am")."""
    m = re.search(
        r"(?:\b(?i:my name is|mera naam|maru naam)|मेरा नाम|મારું નામ)\s+"
        r"([^\W\d_][^\s,.!?;:]{1,29}(?: [A-Z][a-z]{1,29})?)",
        text,
    )
    return m.group(1) if m else None


def amount_in(text: str) -> float | None:
    """ "under 2 lakh" -> 200000, "50k to 1 lakh" -> 100000 (the upper limit)."""
    amounts = []
    for m in re.finditer(_AMOUNT, text, re.I):
        found = stated_budget("budget " + m.group(0).strip())
        if found:
            amounts.append(found[1])
    return max(amounts, default=None)


def stated_budget(text: str) -> tuple[str, float] | None:
    """The customer's own budget words and the amount in rupees, or None."""
    m = BUDGET.search(text)
    if not m:
        return None
    said = (m.group(1) or m.group(2)).strip()
    number = re.search(r"\d[\d,]*(?:\.\d+)?", said)
    unit = said[number.end() :].strip(" .").casefold()
    scale = _UNITS.get(unit) or _UNITS.get(unit[:1], 1)
    amount = float(number.group(0).replace(",", "")) * scale
    return (said, amount) if amount >= 1000 else None


def asks_meeting(text: str) -> bool:
    # Questions about a feature and negative requests must not create an enquiry action.
    if re.search(r"\b(?:do not|don't|never|cancel|not now)\b|मत |नहीं |નહીં|ના કરો", text, re.I):
        return False
    if re.search(
        r"^\s*(?:how|what|do you|can (?:you|the bot|your (?:bot|assistant)))\b", text, re.I
    ) and not re.search(
        r"\bfor me\b|\bmy (?:appointment|visit|slot|booking|meeting)\b", text, re.I
    ):
        return False
    return bool(
        re.search(
            r"^\s*(?:please\s+)?(?:book|schedule|arrange|request)\b.{0,40}\b(meeting|call|callback|consultation|discussion)\b"
            r"|\b(?:please|i want|i need|i would like|i'd like|can we|let's|let us)\b.{0,55}\b(meeting|call|callback|consultation|discussion)\b"
            r"|\bcall me\b|\b(?:book|schedule)\b.{0,40}\bfor me\b"
            r"|\b(?:can|could|may|shall) (?:i|we) (?:come|visit)\b(?!\s+back)|\bsee\b.{0,30}\bin person\b"
            r"|\b(?:showroom|store|shop|dukaa?n)\b.{0,12}\b(?:aana|aane|aaun|aavvu|avvu|aavu)\b"
            # Store/showroom visits (retail packs): explicit visit or appointment requests only.
            r"|\b(?:book|schedule|arrange|fix|plan|want|like|need)\b.{0,40}\b(?:appointment|(?:store|showroom|shop|boutique) visit)\b"
            r"|\b(?:book|schedule|arrange|fix)\b.{0,25}\bvisit\b"
            r"|\b(?:visit|come to|come by|drop by|stop by)\b.{0,20}\b(?:your |the )?(?:store|showroom|shop|boutique)\b"
            r"|(?:शोरूम|स्टोर|दुकान).{0,20}(?:आना|आऊँ|आऊं|आएँ|आएं|विज़िट|विजिट)"
            r"|(?:શોરૂમ|સ્ટોર|દુકાન).{0,20}(?:આવવું|આવીશ|આવવા|મુલાકાત)"
            r"|(?:मीटिंग|बैठक).{0,20}(?:चाहिए|रखें|करें|तय)|(?:बुक|तय).{0,10}(?:मीटिंग|बैठक)|कॉल करें"
            r"|(?:મીટિંગ|મુલાકાત).{0,20}(?:ગોઠવો|જોઈએ|રાખો)|કૉલ કરો",
            text,
            re.I,
        )
    )


def asks_contact(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:contact details|your (?:email|website|phone|address|number)|how (?:can|do) i contact)\b|आपका (?:ईमेल|पता|फोन|नंबर)|તમારું (?:ઈમેલ|સરનામું|નંબર)",
            text,
            re.I,
        )
    )


COPY = {
    "auto_intro": {
        "en": "I'm {brand}'s AI assistant. We save this chat and enquiry details locally. Send HUMAN for our team or STOP to pause replies.",
        "hi": "मैं {brand} का AI सहायक हूँ। यह चैट और पूछताछ की जानकारी स्थानीय रूप से सहेजी जाती है। टीम के लिए HUMAN या जवाब रोकने के लिए STOP भेजें।",
        "gu": "હું {brand} નો AI સહાયક છું. આ ચેટ અને પૂછપરછની વિગતો સ્થાનિક રીતે સાચવવામાં આવે છે. ટીમ માટે HUMAN અથવા જવાબો રોકવા STOP મોકલો.",
    },
    "welcome": {
        "en": "Hi! I'm {brand}'s AI assistant. I can explain our services and understand your business needs. We store this demo chat and enquiry details locally. Send HUMAN for a person or STOP to end. What does your business do?",
        "hi": "नमस्ते! मैं {brand} का AI सहायक हूँ। मैं हमारी सेवाओं और आपकी ज़रूरतों पर बात कर सकता हूँ। यह डेमो चैट और पूछताछ की जानकारी स्थानीय रूप से सहेजी जाती है। इंसान से बात करने के लिए HUMAN और रोकने के लिए STOP भेजें। आपका व्यवसाय क्या करता है?",
        "gu": "નમસ્તે! હું {brand} નો AI સહાયક છું. હું અમારી સેવાઓ અને તમારી જરૂરિયાતો વિશે વાત કરી શકું છું. આ ડેમો ચેટ અને પૂછપરછની વિગતો સ્થાનિક રીતે સાચવવામાં આવે છે. વ્યક્તિ સાથે વાત કરવા HUMAN અને બંધ કરવા STOP મોકલો. તમારો વ્યવસાય શું કરે છે?",
    },
    "fallback": {
        "en": "I'm having trouble answering right now. Please try a short text message, or send HUMAN for our team.",
        "hi": "अभी जवाब देने में परेशानी हो रही है। कृपया छोटा टेक्स्ट संदेश भेजें या हमारी टीम के लिए HUMAN भेजें।",
        "gu": "હમણાં જવાબ આપવામાં મુશ્કેલી છે. કૃપા કરીને ટૂંકો ટેક્સ્ટ સંદેશ મોકલો અથવા અમારી ટીમ માટે HUMAN મોકલો.",
    },
    "unknown": {
        "en": "That information isn't currently available in my approved company details. Send HUMAN to connect with our team.",
        "hi": "यह जानकारी अभी मेरी स्वीकृत कंपनी जानकारी में उपलब्ध नहीं है। हमारी टीम से जुड़ने के लिए HUMAN भेजें।",
        "gu": "આ માહિતી હાલમાં મારી મંજૂર કંપની વિગતોમાં ઉપલબ્ધ નથી. અમારી ટીમ સાથે જોડાવા HUMAN મોકલો.",
    },
    "price": {
        "en": "Approved pricing is not currently available. Our team can discuss your requirements and provide a quotation. Send HUMAN to connect with them.",
        "hi": "स्वीकृत कीमत अभी उपलब्ध नहीं है। हमारी टीम आपकी ज़रूरतों पर चर्चा करके कोटेशन दे सकती है। टीम से जुड़ने के लिए HUMAN भेजें।",
        "gu": "મંજૂર કિંમત હાલમાં ઉપલબ્ધ નથી. અમારી ટીમ તમારી જરૂરિયાતો સમજીને ક્વોટેશન આપી શકે છે. ટીમ સાથે જોડાવા HUMAN મોકલો.",
    },
    "media": {
        "en": "This demo supports text messages. Please type what you'd like help with; I can't interpret that attachment.",
        "hi": "यह डेमो टेक्स्ट संदेशों के लिए है। कृपया अपनी ज़रूरत लिखें; मैं इस अटैचमेंट को समझ नहीं सकता।",
        "gu": "આ ડેમો ટેક્સ્ટ સંદેશો માટે છે. કૃપા કરીને તમારી જરૂરિયાત લખો; હું આ જોડાણ સમજી શકતો નથી.",
    },
    "meeting_saved": {
        "en": "I've saved your discussion request for our team. A calendar appointment has not been booked. What time would you prefer to be contacted?",
        "hi": "मैंने हमारी टीम के लिए आपकी चर्चा का अनुरोध सहेज लिया है। कैलेंडर में अपॉइंटमेंट बुक नहीं हुआ है। आप किस समय संपर्क चाहेंगे?",
        "gu": "મેં અમારી ટીમ માટે તમારી ચર્ચાની વિનંતી સાચવી છે. કેલેન્ડરમાં એપોઇન્ટમેન્ટ બુક થઈ નથી. તમારો સંપર્ક કયા સમયે કરવો ગમશે?",
    },
    "lead_saved": {
        "en": "I've saved the enquiry details you shared for our team.",
        "hi": "मैंने आपकी साझा की गई पूछताछ की जानकारी हमारी टीम के लिए सहेज ली है।",
        "gu": "મેં તમે આપેલી પૂછપરછની વિગતો અમારી ટીમ માટે સાચવી છે.",
    },
    "discovery": {
        "en": "Which repetitive task takes the most time in your business?",
        "hi": "आपके व्यवसाय में कौन सा बार-बार होने वाला काम सबसे अधिक समय लेता है?",
        "gu": "તમારા વ્યવસાયમાં કયું વારંવાર થતું કામ સૌથી વધુ સમય લે છે?",
    },
}


COPY["price_caveat"] = {
    "en": "A final quotation depends on the agreed scope.",
    "hi": "अंतिम कोटेशन तय कार्यक्षेत्र पर निर्भर करता है।",
    "gu": "અંતિમ ક્વોટેશન નક્કી કરેલા કાર્યક્ષેત્ર પર આધારિત છે.",
}
COPY["meeting_next_step"] = {"en": "Discussion requested"}
# Booking follow-ups. Trusted wording only: the model never confirms or reads back a slot.
# {when} is the customer's preferred day/time as the bot understood it.
COPY["meeting_saved_with_time"] = {
    "en": "Noted: {when}. Your request is saved for this day and time. It isn't confirmed yet — our team will confirm your slot shortly.",
    "hi": "नोट कर लिया: {when}। इस दिन और समय के लिए आपका अनुरोध सहेज लिया गया है। यह अभी कन्फर्म नहीं है — हमारी टीम जल्द ही आपका स्लॉट कन्फर्म करेगी।",
    "gu": "નોંધ્યું: {when}. આ દિવસ અને સમય માટે તમારી વિનંતી સાચવી છે. તે હજી કન્ફર્મ નથી — અમારી ટીમ ટૂંક સમયમાં તમારો સ્લોટ કન્ફર્મ કરશે.",
}
COPY["visit_time_noted"] = {
    "en": "Noted: {when}. I've saved this day and time on your request — our team will confirm your slot shortly.",
    "hi": "नोट कर लिया: {when}। यह दिन और समय आपके अनुरोध में सहेज लिया है — हमारी टीम जल्द ही आपका स्लॉट कन्फर्म करेगी।",
    "gu": "નોંધ્યું: {when}. આ દિવસ અને સમય તમારી વિનંતીમાં સાચવ્યો છે — અમારી ટીમ ટૂંક સમયમાં તમારો સ્લોટ કન્ફર્મ કરશે.",
}
COPY["visit_time_flexible"] = {
    "en": "Great, noted that you're flexible on timing. Our team will suggest a slot and confirm it with you shortly. If a particular day or time suits you best, just tell me.",
    "hi": "बढ़िया, नोट कर लिया कि आपका समय लचीला है। हमारी टीम एक स्लॉट सुझाकर जल्द ही कन्फर्म करेगी। अगर कोई खास दिन या समय बेहतर हो, तो बता दीजिए।",
    "gu": "સરસ, નોંધ્યું કે તમારો સમય અનુકૂળ છે. અમારી ટીમ એક સ્લોટ સૂચવીને ટૂંક સમયમાં કન્ફર્મ કરશે. કોઈ ખાસ દિવસ કે સમય વધુ અનુકૂળ હોય તો જણાવો.",
}
# Auto-confirmed visits. {hours} is the dashboard's visiting hours, {day} a day such as
# "Tomorrow", {time} a time such as "2 PM", {when} "tomorrow at 2 PM".
COPY["visit_ask_day"] = {
    "en": "We're open {hours}. Which day would you like to come in?",
    "hi": "हम {hours} खुले हैं। आप किस दिन आना चाहेंगे?",
    "gu": "અમે {hours} ખુલ્લા છીએ. આપ કયા દિવસે આવવા માંગો છો?",
}
COPY["visit_ask_day_for_time"] = {
    "en": "Which day would you like to come at {time}? We're open {hours}.",
    "hi": "आप {time} बजे किस दिन आना चाहेंगे? हम {hours} खुले हैं।",
    "gu": "આપ {time} વાગ્યે કયા દિવસે આવવા માંગો છો? અમે {hours} ખુલ્લા છીએ.",
}
COPY["visit_offer_hours"] = {
    "en": "{day} we're open {hours}. What time suits you?",
    "hi": "{day} हम {hours} खुले हैं। आपके लिए कौन सा समय ठीक रहेगा?",
    "gu": "{day} અમે {hours} ખુલ્લા છીએ. આપને કયો સમય અનુકૂળ છે?",
}
COPY["visit_time_unclear"] = {
    "en": "Please tell me one exact time. {day} we're open {hours}. What time suits you (for example 2:30 PM)?",
    "hi": "कृपया एक तय समय बताइए। {day} हम {hours} खुले हैं। कौन सा समय ठीक रहेगा (जैसे 2:30 PM)?",
    "gu": "કૃપા કરીને એક ચોક્કસ સમય જણાવો. {day} અમે {hours} ખુલ્લા છીએ. કયો સમય અનુકૂળ છે (જેમ કે 2:30 PM)?",
}
COPY["visit_time_outside"] = {
    "en": "Sorry, {time} isn't available. {day} we're open {hours}. What time suits you?",
    "hi": "माफ़ कीजिए, {time} उपलब्ध नहीं है। {day} हम {hours} खुले हैं। कौन सा समय ठीक रहेगा?",
    "gu": "માફ કરશો, {time} ઉપલબ્ધ નથી. {day} અમે {hours} ખુલ્લા છીએ. કયો સમય અનુકૂળ છે?",
}
COPY["visit_today_closed"] = {
    "en": "We're closed for the rest of today. We're open {hours}. Which other day would you like to come in?",
    "hi": "आज के लिए हमारा समय समाप्त हो गया है। हम {hours} खुले हैं। आप किस और दिन आना चाहेंगे?",
    "gu": "આજ માટે અમારો સમય પૂરો થયો છે. અમે {hours} ખુલ્લા છીએ. આપ બીજા કયા દિવસે આવવા માંગો છો?",
}
COPY["visit_confirmed"] = {
    "en": "Confirmed: your appointment is booked for {when}. See you then!",
    "hi": "कन्फर्म: आपकी अपॉइंटमेंट {when} के लिए बुक है। जल्द मिलते हैं!",
    "gu": "કન્ફર્મ: આપની એપોઇન્ટમેન્ટ {when} માટે બુક છે. મળીએ ત્યારે!",
}
COPY["booking_status_requested"] = {
    "en": "Not confirmed yet. Your request for {when} is with our team, and they will message or call you shortly to confirm the slot.",
    "hi": "अभी कन्फर्म नहीं हुआ है। {when} के लिए आपका अनुरोध हमारी टीम के पास है, वे जल्द ही संदेश या कॉल करके स्लॉट कन्फर्म करेंगे।",
    "gu": "હજી કન્ફર્મ થયું નથી. {when} માટે તમારી વિનંતી અમારી ટીમ પાસે છે, તેઓ ટૂંક સમયમાં સંદેશ કે કૉલ કરીને સ્લોટ કન્ફર્મ કરશે.",
}
COPY["booking_status_needs_time"] = {
    "en": "Not confirmed yet. Your request is with our team. Which day and time suit you best? Our team will then confirm your slot.",
    "hi": "अभी कन्फर्म नहीं हुआ है। आपका अनुरोध हमारी टीम के पास है। आपके लिए कौन सा दिन और समय सबसे अच्छा है? फिर हमारी टीम स्लॉट कन्फर्म करेगी।",
    "gu": "હજી કન્ફર્મ થયું નથી. તમારી વિનંતી અમારી ટીમ પાસે છે. તમને કયો દિવસ અને સમય સૌથી અનુકૂળ છે? પછી અમારી ટીમ સ્લોટ કન્ફર્મ કરશે.",
}
COPY["booking_status_confirmed"] = {
    "en": "Yes, your slot is confirmed for {when}. Send HUMAN if you need to change it.",
    "hi": "हाँ, आपका स्लॉट {when} के लिए कन्फर्म है। बदलना हो तो HUMAN भेजें।",
    "gu": "હા, તમારો સ્લોટ {when} માટે કન્ફર્મ છે. બદલવો હોય તો HUMAN મોકલો.",
}
COPY["booking_status_confirmed_no_time"] = {
    "en": "Yes, your slot is confirmed by our team. Send HUMAN if you need the details or want to change it.",
    "hi": "हाँ, हमारी टीम ने आपका स्लॉट कन्फर्म कर दिया है। विवरण या बदलाव के लिए HUMAN भेजें।",
    "gu": "હા, અમારી ટીમે તમારો સ્લોટ કન્ફર્મ કર્યો છે. વિગતો કે ફેરફાર માટે HUMAN મોકલો.",
}
COPY["booking_status_completed"] = {
    "en": "Our records show your last appointment is completed. Would you like a new one? Tell me which day and time suit you best.",
    "hi": "हमारे रिकॉर्ड के अनुसार आपकी पिछली अपॉइंटमेंट पूरी हो चुकी है। क्या आप नई चाहेंगे? बताइए कौन सा दिन और समय ठीक रहेगा।",
    "gu": "અમારા રેકોર્ડ મુજબ તમારી છેલ્લી એપોઇન્ટમેન્ટ પૂર્ણ થઈ ગઈ છે. નવી જોઈએ છે? કયો દિવસ અને સમય અનુકૂળ છે તે જણાવો.",
}
COPY["booking_status_cancelled"] = {
    "en": "Your earlier request was cancelled. Would you like to request a new slot? Tell me which day and time suit you best.",
    "hi": "आपका पिछला अनुरोध रद्द हो गया था। क्या आप नया स्लॉट चाहेंगे? बताइए कौन सा दिन और समय ठीक रहेगा।",
    "gu": "તમારી અગાઉની વિનંતી રદ થઈ હતી. નવો સ્લોટ જોઈએ છે? કયો દિવસ અને સમય અનુકૂળ છે તે જણાવો.",
}
COPY["booking_status_none"] = {
    "en": "I don't see a slot request from you yet. Would you like to request one? Tell me which day and time suit you best.",
    "hi": "मुझे अभी आपका कोई स्लॉट अनुरोध नहीं दिख रहा। क्या आप अनुरोध करना चाहेंगे? बताइए कौन सा दिन और समय ठीक रहेगा।",
    "gu": "મને હજી તમારી કોઈ સ્લોટ વિનંતી દેખાતી નથી. વિનંતી કરવી છે? કયો દિવસ અને સમય અનુકૂળ છે તે જણાવો.",
}

COPY["visit_cancelled"] = {
    "en": "Your visit is cancelled. If you'd like to come another time, just tell me a day and time.",
    "hi": "आपकी विज़िट रद्द कर दी गई है। किसी और समय आना चाहें तो दिन और समय बता दीजिए।",
    "gu": "આપની મુલાકાત રદ કરી છે. બીજા કોઈ સમયે આવવું હોય તો દિવસ અને સમય જણાવો.",
}
COPY["visit_change_ask"] = {
    "en": "No problem. Would you like another day and time, or should I cancel your visit? Send a new day and time, or CANCEL.",
    "hi": "कोई बात नहीं। क्या आप दूसरा दिन और समय चाहेंगे, या विज़िट रद्द करनी है? नया दिन और समय भेजें, या CANCEL लिखें।",
    "gu": "કોઈ વાંધો નહીં. આપને બીજો દિવસ અને સમય જોઈએ છે, કે મુલાકાત રદ કરવી છે? નવો દિવસ અને સમય મોકલો, અથવા CANCEL લખો.",
}
COPY["visit_slot_full"] = {
    "en": "Sorry, {time} is already taken. {day} these times are free: {times}. Which one suits you?",
    "hi": "माफ़ कीजिए, {time} पहले से बुक है। {day} ये समय खाली हैं: {times}। कौन सा ठीक रहेगा?",
    "gu": "માફ કરશો, {time} પહેલેથી બુક છે. {day} આ સમય ખાલી છે: {times}. કયો અનુકૂળ છે?",
}
COPY["visit_day_full"] = {
    "en": "Sorry, {day} is fully booked. Which other day would you like to come in?",
    "hi": "माफ़ कीजिए, {day} सभी समय बुक हैं। आप किस और दिन आना चाहेंगे?",
    "gu": "માફ કરશો, {day} બધા સમય બુક છે. આપ બીજા કયા દિવસે આવવા માંગો છો?",
}
COPY["booking_status_past"] = {
    "en": "Your last visit was booked for {when}, which has passed. Would you like to plan another? Tell me which day and time suit you.",
    "hi": "आपकी पिछली विज़िट {when} के लिए बुक थी, जो बीत चुकी है। क्या आप दूसरी विज़िट चाहेंगे? दिन और समय बताइए।",
    "gu": "આપની છેલ્લી મુલાકાત {when} માટે બુક હતી, જે વીતી ગઈ છે. બીજી મુલાકાત ગોઠવવી છે? દિવસ અને સમય જણાવો.",
}
COPY["items_intro"] = {
    "en": "Here are some options that may suit you:",
    "hi": "ये विकल्प आपके लिए ठीक हो सकते हैं:",
    "gu": "આ વિકલ્પો આપને અનુકૂળ હોઈ શકે:",
}
COPY["items_closest"] = {
    "en": "I don't have an exact match, but these are the closest:",
    "hi": "बिल्कुल वैसा तो नहीं है, पर ये सबसे मिलते-जुलते हैं:",
    "gu": "બરાબર એવું તો નથી, પણ આ સૌથી નજીકના છે:",
}
COPY["greeting"] = {
    "en": "Hello! How can I help you today?",
    "hi": "नमस्ते! आज मैं आपकी क्या मदद कर सकता हूँ?",
    "gu": "નમસ્તે! આજે હું આપની શું મદદ કરી શકું?",
}
COPY["items_over_budget"] = {
    "en": "Nothing is within that budget right now. These are our lowest-priced options:",
    "hi": "इस बजट में अभी कुछ नहीं है। हमारे सबसे कम कीमत वाले विकल्प ये हैं:",
    "gu": "આ બજેટમાં હાલ કંઈ નથી. અમારા સૌથી ઓછી કિંમતના વિકલ્પો આ છે:",
}
COPY["items_none"] = {
    "en": "I don't have a match within that budget. Would you like to raise it a little or see a different option? You can also send HUMAN for our team.",
    "hi": "इस बजट में अभी कोई मेल नहीं मिला। क्या आप बजट थोड़ा बढ़ाना या कोई और विकल्प देखना चाहेंगे? टीम के लिए HUMAN भेजें।",
    "gu": "આ બજેટમાં હાલ કોઈ મેળ મળ્યો નથી. શું આપ બજેટ થોડું વધારવા કે બીજો વિકલ્પ જોવા માંગો છો? ટીમ માટે HUMAN મોકલો.",
}
COPY["items_caveat"] = {
    "en": "Our team confirms final prices and availability.",
    "hi": "अंतिम कीमत और उपलब्धता हमारी टीम बताएगी।",
    "gu": "અંતિમ કિંમત અને ઉપલબ્ધતા અમારી ટીમ જણાવશે.",
}
COPY["item_price_on_request"] = {
    "en": "Price on request",
    "hi": "कीमत के लिए टीम से पूछें",
    "gu": "કિંમત માટે ટીમને પૂછો",
}
COPY["handoff_ack"] = {
    "en": "Of course. Our team will take it from here and reply in this chat.",
    "hi": "ज़रूर। अब हमारी टीम इसी चैट में आपको जवाब देगी।",
    "gu": "ચોક્કસ. હવે અમારી ટીમ આ જ ચેટમાં આપને જવાબ આપશે.",
}
COPY["follow_up"] = {
    "en": "Hi{name}, this is {brand}. You messaged us recently. Can we help you with anything else?",
    "hi": "नमस्ते{name}, {brand} से। आपने हाल ही में हमें संदेश भेजा था। क्या हम और मदद कर सकते हैं?",
    "gu": "નમસ્તે{name}, {brand} તરફથી. આપે તાજેતરમાં અમને સંદેશ મોકલ્યો હતો. અમે બીજી કોઈ મદદ કરી શકીએ?",
}
COPY["follow_up_item"] = {
    "en": "Hi{name}, this is {brand}. You were looking at our {item}. Would you like more details or similar options?",
    "hi": "नमस्ते{name}, {brand} से। आपने हमारा {item} देखा था। क्या आपको और जानकारी या ऐसे ही विकल्प चाहिए?",
    "gu": "નમસ્તે{name}, {brand} તરફથી. આપે અમારું {item} જોયું હતું. વધુ વિગતો કે આવા બીજા વિકલ્પો જોઈએ છે?",
}

DEFAULT_BRAND = "Lets Automation"
BASE_COPY = {key: dict(value) for key, value in COPY.items()}
BRAND = DEFAULT_BRAND
ALLOW_PLAIN_NUMBERS = False


def configure(brand: str | None = None, overrides: dict | None = None, plain_numbers=False):
    """Apply a knowledge pack's brand, owner-approved copy and number policy.

    Called whenever a Knowledge pack loads; always starts again from the defaults so
    one pack's wording never leaks into another.
    """
    global COPY, BRAND, ALLOW_PLAIN_NUMBERS
    merged = {key: dict(value) for key, value in BASE_COPY.items()}
    for key, value in (overrides or {}).items():
        if key not in merged or not isinstance(value, dict) or not isinstance(value.get("en"), str):
            raise ValueError(f"copy.json: unknown key or missing English text for {key!r}.")
        merged[key].update({k: v for k, v in value.items() if k in {"en", "hi", "gu"}})
    COPY = merged
    BRAND = brand or DEFAULT_BRAND
    ALLOW_PLAIN_NUMBERS = bool(plain_numbers)


def copy(key: str, language: str) -> str:
    return COPY[key].get(language, COPY[key]["en"]).replace("{brand}", BRAND)


# Product specifications such as 18K gold or 0.50 ct are allowed when a pack enables
# plain numbers; anything that could read as an invented price is still blocked.
_KARAT = re.compile(r"\b(?:9|10|14|18|22|24)\s?(?:k|kt|karat|carat)\b", re.I)
_PRICE_LIKE_NUMBER = re.compile(
    r"\d{4,}|\d{1,3}(?:,\d{2,3})+|\d+(?:\.\d+)?\s?(?:k|l|lac|lacs|lakhs?|cr|crores?)\b|/-", re.I
)


def safe_text(reply: str, secrets: list[str], limit: int) -> str | None:
    """The model's own sentence if it makes no commercial or action claim, else None."""
    # Commercial figures and action confirmations are rendered by trusted code instead.
    unsafe = re.search(
        (r"[₹$€£%]" if ALLOW_PLAIN_NUMBERS else r"[₹$€£%\d\u0966-\u096f\u0ae6-\u0aef]")
        + r"|\b(INR|USD|EUR|rupees?|dollars?|percent|thousand|lakh|crore|hundred|guarantee[ds]?|discount|free of charge|no charge|free trial|free audit|complimentary)\b"
        r"|रुपये|हजार|लाख|करोड़|प्रतिशत|गारंटी|मुफ्त|રૂપિયા|હજાર|લાખ|કરોડ|ટકા|ગેરંટી|મફત"
        r"|\b(booked|scheduled|confirmed|emailed|connected you|notified)\b"
        # "Lab-created diamonds" describes a product; "we created / your request was sent" claims an action.
        r"|\b(?:i|we)(?:'ve| have|'ll| will)?(?: \w+){0,2} (?:saved?|sent|send|created?|updated?|deleted?)\b"
        r"|\b(?:has|have) been (?:saved|sent|created|updated|deleted)\b"
        r"|\b(?:your|the) (?:\w+ ){1,3}(?:is|are|was|were) (?:saved|sent|created|updated|deleted)\b"
        r"|^\W*(?:saved|sent|created|updated|deleted)\b"
        r"|सहेज|बुक|भेज दिया|संपर्क कर दिया|सुनिश्चित|सफलतापूर्वक|સાચવ|બુક"
        # "The team will confirm / can send it" is fine; "it is confirmed / sent" is a claim.
        r"|पुष्टि(?!\s*(?:करेग|करेंग|कर सकत))|પુષ્ટિ(?!\s*(?:કરશે|કરી શક))"
        r"|મોકલી(?!\s*(?:આપશે|શક|દેશે))",
        reply,
        re.I,
    )
    if ALLOW_PLAIN_NUMBERS and not unsafe:
        unsafe = _PRICE_LIKE_NUMBER.search(_KARAT.sub("", reply))
    if unsafe or not reply.strip() or any(s and len(s) >= 8 and s in reply for s in secrets):
        return None
    return reply.strip()[:limit]


def safe_model_reply(reply: str, language: str, secrets: list[str], limit: int) -> str:
    return safe_text(reply, secrets, limit) or copy("unknown", language)
