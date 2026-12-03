"""Lightweight, transparent text analysis used by the inbox, insights and guards.

Everything here is rule based (word lists and patterns) so results are explainable
and need no external model.
"""

import re
from typing import Iterable

POSITIVE_WORDS = {
    "love", "loved", "loving", "great", "amazing", "awesome", "thanks", "thank",
    "good", "excellent", "happy", "best", "perfect", "nice", "helpful",
    "recommend", "wonderful", "fantastic", "inspiring", "beautiful", "superb",
    "satisfied", "impressed", "brilliant", "delighted", "pleasant", "appreciate",
    "quick", "fast", "glad", "congratulations", "proud",
}
NEGATIVE_WORDS = {
    "late", "delay", "delayed", "worst", "terrible", "bad", "rude", "angry",
    "disappointed", "disappointing", "refund", "broken", "damaged", "useless",
    "horrible", "never", "waste", "scam", "fraud", "complaint", "poor",
    "pathetic", "disgusting", "problem", "issue", "ignored", "unacceptable",
    "cheated", "missing", "defective", "worse", "awful", "frustrated",
    "frustrating", "stuck", "still nothing", "not received", "no response",
    "didn't respond", "not working", "waiting", "closed my ticket",
}
POSITIVE_SYMBOLS = ("❤", "😍", "👍", "🙏", "😊", "🎉")
NEGATIVE_SYMBOLS = ("😡", "👎", "😠", "🤬", "😞")

THEMES = {
    "delivery delay": (
        "delay", "delayed", "late", "still nothing", "not received", "dispatch",
        "shipping", "shipment", "delivery", "courier", "tracking", "promised in",
    ),
    "refund": ("refund", "money back", "reimburse", "voucher", "compensation"),
    "product quality": (
        "damaged", "broken", "defective", "quality", "cracked", "faulty",
        "not working", "poor finish", "scratch",
    ),
    "staff & service": (
        "rude", "staff", "support", "service", "ignored", "no response",
        "agent", "behaviour", "behavior", "waiting",
    ),
    "pricing": ("price", "expensive", "overpriced", "discount", "cost", "offer"),
    "billing": ("billing", "invoice", "payment", "charged", "counter"),
    "assembly & installation": ("assembly", "install", "installation", "setup"),
}

SPAM_PHRASES = (
    "follow for", "follow me", "giveaway", "free followers", "click here",
    "dm for promo", "dm for collab", "check my bio", "buy followers", "link in bio",
)
THREAT_PHRASES = (
    "kill you", "i will find you", "hurt you", "burn your", "beat you",
    "come to your house", "you will pay", "watch your back", "bomb",
)

SCRIPT_RANGES = (
    ("Hindi", 0x0900, 0x097F),
    ("Bengali", 0x0980, 0x09FF),
    ("Punjabi", 0x0A00, 0x0A7F),
    ("Gujarati", 0x0A80, 0x0AFF),
    ("Odia", 0x0B00, 0x0B7F),
    ("Tamil", 0x0B80, 0x0BFF),
    ("Telugu", 0x0C00, 0x0C7F),
    ("Kannada", 0x0C80, 0x0CFF),
    ("Malayalam", 0x0D00, 0x0D7F),
    ("Urdu", 0x0600, 0x06FF),
)

ORDER_ID = re.compile(
    r"(?:order\s*(?:no\.?|number|id)?\s*#?\s*|#)([A-Za-z0-9]{2,}-[A-Za-z0-9-]{3,}|\d{5,})",
    re.IGNORECASE,
)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s-]?)?(?:\d[\s-]?){9,11}(?!\d)")


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z']+", text.lower())


def analyze_sentiment(text: str) -> tuple[str, float]:
    """Return (label, confidence 0..1) from simple lexicon counts."""
    lowered = (text or "").lower()
    tokens = _tokens(lowered)
    positive = sum(1 for token in tokens if token in POSITIVE_WORDS)
    negative = sum(1 for token in tokens if token in NEGATIVE_WORDS)
    for phrase in (word for word in NEGATIVE_WORDS if " " in word):
        negative += lowered.count(phrase)
    positive += sum(lowered.count(symbol) for symbol in POSITIVE_SYMBOLS)
    negative += sum(lowered.count(symbol) for symbol in NEGATIVE_SYMBOLS)
    if "?" in lowered and not positive and not negative:
        return "neutral", 0.5
    if positive == negative:
        return "neutral", 0.5
    label = "positive" if positive > negative else "negative"
    total = positive + negative
    confidence = min(0.99, 0.5 + 0.5 * (abs(positive - negative) / (total + 1)) + 0.05 * total)
    return label, round(confidence, 2)


def sentiment_value(label: str) -> int:
    return {"positive": 1, "negative": -1}.get(label, 0)


def detect_themes(text: str) -> list[str]:
    lowered = (text or "").lower()
    found = []
    for theme, keywords in THEMES.items():
        if any(keyword in lowered for keyword in keywords):
            found.append(theme)
    return found


def detect_language(text: str) -> str:
    """Detect the dominant script; Latin text is reported as English."""
    counts: dict[str, int] = {}
    for char in text or "":
        code = ord(char)
        for name, start, end in SCRIPT_RANGES:
            if start <= code <= end:
                counts[name] = counts.get(name, 0) + 1
                break
    if counts:
        return max(counts, key=counts.get)
    return "English"


def extract_order_ids(text: str) -> list[str]:
    return sorted({match.group(1).upper() for match in ORDER_ID.finditer(text or "")})


def term_regex(term: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(term.strip()) + r"(?!\w)", re.IGNORECASE)


def matches_term(text: str, term: str) -> bool:
    term = (term or "").strip()
    return bool(term) and bool(term_regex(term).search(text or ""))


def first_match(text: str, terms: Iterable[str]) -> str | None:
    for term in terms:
        if matches_term(text, term):
            return term
    return None


def find_abuse(text: str, words: Iterable[str]) -> str | None:
    """Return the first banned word/phrase found, ignoring case and spacing tricks."""
    lowered = re.sub(r"\s+", " ", (text or "").lower())
    squashed = re.sub(r"[^a-z0-9 ]", "", lowered)
    for word in words:
        word = word.strip().lower()
        if not word:
            continue
        pattern = re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])")
        if pattern.search(lowered) or pattern.search(squashed):
            return word
    return None


def abuse_category(text: str, is_public: bool, leadership_hit: bool) -> str | None:
    lowered = (text or "").lower()
    if any(phrase in lowered for phrase in THREAT_PHRASES):
        return "threat"
    return None


def is_spam(text: str) -> bool:
    lowered = (text or "").lower()
    return any(phrase in lowered for phrase in SPAM_PHRASES) or lowered.count("#") >= 6


def mask_words(text: str, words: Iterable[str]) -> str:
    masked = text or ""
    for word in words:
        word = word.strip()
        if word:
            masked = re.sub(
                r"(?<![A-Za-z0-9])" + re.escape(word) + r"(?![A-Za-z0-9])",
                lambda match: "*" * len(match.group(0)),
                masked,
                flags=re.IGNORECASE,
            )
    return masked


def pii_found(text: str) -> list[str]:
    found = []
    if EMAIL.search(text or ""):
        found.append("email")
    if PHONE.search(text or ""):
        found.append("phone")
    return found


def mask_pii(text: str) -> str:
    return PHONE.sub("[phone]", EMAIL.sub("[email]", text or ""))


MONEY_PATTERN = re.compile(
    r"(₹|\$|€|£|rs\.?\s?\d|inr\s?\d|\brefund|\bvoucher|\bcompensat|\bdiscount|\bcoupon|\bcashback|\bcredit note|\bgoodwill)",
    re.IGNORECASE,
)


def mentions_money(text: str) -> bool:
    return bool(MONEY_PATTERN.search(text or ""))
