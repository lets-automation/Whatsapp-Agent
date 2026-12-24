import re

from app.models import Language


def language_of(text: str, previous: str = "en") -> Language:
    lower = text.casefold()
    if re.search(r"[\u0a80-\u0aff]", text) or re.search(r"\bgujarati\b", lower):
        return "gu"
    if re.search(r"[\u0900-\u097f]", text) or re.search(r"\bhindi\b", lower):
        return "hi"
    if re.search(r"\benglish\b", lower):
        return "en"
    return previous if previous in {"en", "hi", "gu"} else "en"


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
            r"\b(price|pricing|cost|quote|quotation|discount|charges|rate|budget)\b|कितन[ाी]|कीमत|दाम|खर्च|ભાવ|કિંમત|ખર્ચ|ketla|kimat",
            text,
            re.I,
        )
    )


def asks_meeting(text: str) -> bool:
    # Questions about a feature and negative requests must not create an enquiry action.
    if re.search(r"\b(?:do not|don't|never|cancel|not now)\b|मत |नहीं |નહીં|ના કરો", text, re.I):
        return False
    if re.search(
        r"^\s*(?:how|what|do you|can (?:you|the bot|your (?:bot|assistant)))\b", text, re.I
    ) and not re.search(r"\bfor me\b", text, re.I):
        return False
    return bool(
        re.search(
            r"^\s*(?:please\s+)?(?:book|schedule|arrange|request)\b.{0,40}\b(meeting|call|callback|consultation|discussion)\b"
            r"|\b(?:please|i want|i need|i would like|i'd like|can we|let's|let us)\b.{0,55}\b(meeting|call|callback|consultation|discussion)\b"
            r"|\bcall me\b|\b(?:book|schedule)\b.{0,40}\bfor me\b"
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


def safe_model_reply(reply: str, language: str, secrets: list[str], limit: int) -> str:
    # Commercial figures and action confirmations are rendered by trusted code instead.
    unsafe = re.search(
        (r"[₹$€£%]" if ALLOW_PLAIN_NUMBERS else r"[₹$€£%\d\u0966-\u096f\u0ae6-\u0aef]")
        + r"|\b(INR|USD|EUR|rupees?|dollars?|percent|thousand|lakh|crore|hundred|guarantee[ds]?|discount|free of charge|no charge|free trial|free audit|complimentary)\b"
        r"|रुपये|हजार|लाख|करोड़|प्रतिशत|गारंटी|मुफ्त|રૂપિયા|હજાર|લાખ|કરોડ|ટકા|ગેરંટી|મફત"
        r"|\b(booked|scheduled|confirmed|saved|sent|emailed|created|updated|deleted|connected you|notified)\b"
        r"|सहेज|बुक|भेज दिया|पुष्टि|संपर्क कर दिया|सुनिश्चित|सफलतापूर्वक|સાચવ|બુક|મોકલી|પુષ્ટિ",
        reply,
        re.I,
    )
    if ALLOW_PLAIN_NUMBERS and not unsafe:
        unsafe = _PRICE_LIKE_NUMBER.search(_KARAT.sub("", reply))
    if unsafe or not reply.strip() or any(s and len(s) >= 8 and s in reply for s in secrets):
        return copy("unknown", language)
    return reply.strip()[:limit]
