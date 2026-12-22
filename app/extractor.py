"""Rule-based extraction of deal details from Indian business news.

Works offline with no API key. It reads headlines such as
"Acme raises $20 Mn led by Tiger Global" or "Tata Steel acquires UK-based X"
and works out the entities, where they are from, the amount and whether the
deal is FDI (money coming into India) or ODI (Indian money going abroad).
For better accuracy on free-form text, set EXTRACTOR=claude.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .config import settings
from .geo import geotag

# ---------------------------------------------------------------- amounts

_NUM = r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_UNIT = (
    r"(?P<unit>billion|bn|b|million|mn|mln|m|crores?|cr|lakhs?|lacs?|thousand|k)?"
)
AMOUNT_RE = re.compile(
    r"(?P<cur>US\s?\$|USD|\$|Rs\.?|INR|₹|€|EUR|£|GBP)\s?" + _NUM + r"\s?" + _UNIT + r"(?![a-z])",
    re.IGNORECASE,
)
# "500 crore rupees" / "20 million dollars" style, without a currency symbol in front.
AMOUNT_WORDS_RE = re.compile(
    _NUM + r"\s?(?P<unit>billion|million|crores?|lakhs?)\s(?P<cur>dollars|rupees)",
    re.IGNORECASE,
)

UNIT_MULTIPLIER = {  # value in base currency units
    "billion": 1e9, "bn": 1e9, "b": 1e9,
    "million": 1e6, "mn": 1e6, "mln": 1e6, "m": 1e6,
    "crore": 1e7, "crores": 1e7, "cr": 1e7,
    "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
    "thousand": 1e3, "k": 1e3,
    "": 1.0,
}


@dataclass
class Amount:
    text: str
    usd_m: float
    inr_cr: float


def _to_amount(match: re.Match, rate: float) -> Optional[Amount]:
    cur = match.group("cur").lower().replace(" ", "")
    unit = (match.group("unit") or "").lower()
    value = float(match.group("num").replace(",", "")) * UNIT_MULTIPLIER.get(unit, 1.0)
    if value <= 0:
        return None
    if "$" in cur or cur in ("usd", "dollars"):
        inr = value * rate
    elif cur in ("€", "eur"):
        inr = value * settings.eur_inr_rate
    elif cur in ("£", "gbp"):
        inr = value * settings.gbp_inr_rate
    else:
        inr = value
    usd = inr / rate
    return Amount(text=match.group(0).strip(), usd_m=round(usd / 1e6, 3), inr_cr=round(inr / 1e7, 2))


def find_amounts(text: str, rate: float | None = None) -> list[Amount]:
    rate = rate or settings.usd_inr_rate
    found: list[tuple[int, Amount]] = []
    for regex in (AMOUNT_RE, AMOUNT_WORDS_RE):
        for match in regex.finditer(text or ""):
            amount = _to_amount(match, rate)
            # Skip bare tiny numbers like "$5" with no unit (usually not deal sizes).
            if amount and (match.group("unit") or amount.usd_m >= 0.05):
                found.append((match.start(), amount))
    return [a for _, a in sorted(found, key=lambda x: x[0])]


def parse_amount(text: str, rate: float | None = None) -> Optional[Amount]:
    amounts = find_amounts(text, rate)
    return amounts[0] if amounts else None


# ---------------------------------------------------------------- places & names

INDIAN_PLACES = [
    "india", "indian", "bengaluru", "bangalore", "mumbai", "delhi", "new delhi", "delhi-ncr", "ncr",
    "gurugram", "gurgaon", "noida", "hyderabad", "chennai", "pune", "kolkata", "ahmedabad",
    "jaipur", "kochi", "chandigarh", "indore", "surat", "lucknow", "coimbatore", "bhubaneswar",
    "thiruvananthapuram", "goa", "nagpur", "vadodara", "mysuru", "gift city", "gujarat",
    "maharashtra", "karnataka", "tamil nadu", "telangana", "kerala", "uttar pradesh", "rajasthan",
    "west bengal", "odisha", "andhra pradesh", "punjab", "haryana", "madhya pradesh", "bihar", "assam",
]
FOREIGN_PLACES = {
    "us": "United States", "u.s.": "United States", "usa": "United States", "american": "United States",
    "silicon valley": "United States", "san francisco": "United States", "new york": "United States",
    "california": "United States", "boston": "United States", "texas": "United States",
    "uk": "United Kingdom", "british": "United Kingdom", "london": "United Kingdom", "britain": "United Kingdom",
    "singapore": "Singapore", "dubai": "UAE", "uae": "UAE", "abu dhabi": "UAE", "emirati": "UAE",
    "saudi": "Saudi Arabia", "riyadh": "Saudi Arabia", "qatar": "Qatar", "qatari": "Qatar",
    "japan": "Japan", "japanese": "Japan", "tokyo": "Japan", "korea": "South Korea", "korean": "South Korea",
    "seoul": "South Korea", "china": "China", "chinese": "China", "hong kong": "Hong Kong",
    "germany": "Germany", "german": "Germany", "berlin": "Germany", "munich": "Germany",
    "france": "France", "french": "France", "paris": "France", "netherlands": "Netherlands",
    "dutch": "Netherlands", "amsterdam": "Netherlands", "switzerland": "Switzerland", "swiss": "Switzerland",
    "sweden": "Sweden", "swedish": "Sweden", "norway": "Norway", "norwegian": "Norway",
    "denmark": "Denmark", "danish": "Denmark", "finland": "Finland", "spain": "Spain", "spanish": "Spain",
    "italy": "Italy", "italian": "Italy", "ireland": "Ireland", "irish": "Ireland",
    "mauritius": "Mauritius", "canada": "Canada", "canadian": "Canada", "toronto": "Canada",
    "australia": "Australia", "australian": "Australia", "sydney": "Australia", "melbourne": "Australia",
    "israel": "Israel", "israeli": "Israel", "tel aviv": "Israel", "indonesia": "Indonesia",
    "indonesian": "Indonesia", "vietnam": "Vietnam", "malaysia": "Malaysia", "thailand": "Thailand",
    "philippines": "Philippines", "africa": "Africa", "african": "Africa", "nigeria": "Nigeria",
    "kenya": "Kenya", "egypt": "Egypt", "brazil": "Brazil", "mexico": "Mexico", "europe": "Europe",
    "european": "Europe", "luxembourg": "Luxembourg", "belgium": "Belgium", "austria": "Austria",
    "poland": "Poland", "taiwan": "Taiwan", "taiwanese": "Taiwan", "bahrain": "Bahrain", "oman": "Oman",
    "kuwait": "Kuwait", "new zealand": "New Zealand", "sri lanka": "Sri Lanka", "bangladesh": "Bangladesh",
    "nepal": "Nepal", "cayman": "Cayman Islands", "global": "",
}

KNOWN_FOREIGN = {
    "softbank": "Japan", "tiger global": "United States", "temasek": "Singapore", "gic": "Singapore",
    "general atlantic": "United States", "kkr": "United States", "blackstone": "United States",
    "warburg pincus": "United States", "carlyle": "United States", "tpg": "United States",
    "bain capital": "United States", "prosus": "Netherlands", "naspers": "South Africa",
    "alibaba": "China", "tencent": "China", "amazon": "United States", "google": "United States",
    "alphabet": "United States", "microsoft": "United States", "meta": "United States",
    "qualcomm": "United States", "nvidia": "United States", "apple": "United States",
    "walmart": "United States", "mubadala": "UAE", "adia": "UAE", "abu dhabi investment authority": "UAE",
    "qia": "Qatar", "qatar investment authority": "Qatar", "pif": "Saudi Arabia",
    "public investment fund": "Saudi Arabia", "cppib": "Canada", "cpp investments": "Canada",
    "ontario teachers": "Canada", "cdpq": "Canada", "goldman sachs": "United States",
    "morgan stanley": "United States", "jp morgan": "United States", "jpmorgan": "United States",
    "insight partners": "United States", "y combinator": "United States", "andreessen horowitz": "United States",
    "a16z": "United States", "coatue": "United States", "dst global": "Russia/UAE",
    "alpha wave": "United States", "steadview": "Hong Kong", "lightrock": "Liechtenstein",
    "mufg": "Japan", "mitsubishi": "Japan", "smbc": "Japan", "mizuho": "Japan", "toyota": "Japan",
    "suzuki": "Japan", "hyundai": "South Korea", "samsung": "South Korea", "foxconn": "Taiwan",
    "ifc": "International", "international finance corporation": "International",
    "asian development bank": "International", "adb": "International",
    "british international investment": "United Kingdom", "bii": "United Kingdom",
    "dfc": "United States", "norfund": "Norway", "fmo": "Netherlands", "proparco": "France",
    "eqt": "Sweden", "brookfield": "Canada", "apollo": "United States", "advent international": "United States",
    "pag": "Hong Kong", "partners group": "Switzerland", "stripe": "United States", "visa": "United States",
    "mastercard": "United States", "paypal": "United States", "sequoia capital": "United States",
    "lightspeed venture": "United States", "accel": "United States", "khosla": "United States",
    "gaw capital": "Hong Kong", "investcorp": "Bahrain", "ADQ".lower(): "UAE", "aramco": "Saudi Arabia",
    "l catterton": "United States", "bertelsmann": "Germany", "jungle ventures": "Singapore",
    "east ventures": "Indonesia", "openspace": "Singapore", "vertex ventures": "Singapore",
    "beenext": "Singapore", "rebright": "Japan", "mistletoe": "Japan", "goodwater": "United States",
    "quona": "United States", "accion": "United States", "omidyar": "United States",
    "b capital": "United States", "lightspeed": "United States", "sequoia": "United States",
    "elevar": "United States", "headline": "United States", "antler": "Singapore",
    "500 global": "United States", "500 startups": "United States", "plug and play": "United States",
    "gsv ventures": "United States", "westbridge": "Mauritius", "a91 partners": "India",
    "truecaller": "Sweden", "spotify": "Sweden", "unilever": "United Kingdom", "nestle": "Switzerland",
    "bosch": "Germany", "siemens": "Germany", "sony": "Japan", "ntt": "Japan", "nissan": "Japan",
    "honda": "Japan", "stellantis": "Netherlands", "airbus": "France", "boeing": "United States",
}
KNOWN_INDIAN = [
    "peak xv", "blume", "kalaari", "chiratae", "stellaris", "elevation capital", "z47",
    "matrix partners india", "3one4", "info edge", "reliance", "tata", "adani", "mahindra",
    "bharti", "airtel", "infosys", "wipro", "hcl", "tcs", "aditya birla", "jsw", "vedanta",
    "zomato", "eternal", "paytm", "flipkart", "ola", "nykaa", "swiggy", "zepto", "lic", "sbi",
    "hdfc", "icici", "kotak", "axis bank", "bajaj", "godrej", "larsen", "l&t", "sun pharma",
    "dr reddy", "cipla", "lupin", "ongc", "ntpc", "bpcl", "iocl", "coal india", "nexus venture",
    "india quotient", "venture catalysts", "inflection point", "lets venture", "letsventure",
    "indian angel network", "sidbi", "nabard", "nvidia india", "ah ventures", "unicorn india",
    "omnivore", "accel india", "prime venture", "a91", "multiples", "kedaara", "chrys capital",
    "chryscapital", "everstone", "motilal oswal", "iifl", "360 one", "avendus", "sequoia india",
    "rainmatter", "zerodha", "campus fund", "next bharat ventures", "transition vc", "faad",
    "nandan capital", "titan capital", "kae capital", "fireside", "gaja capital", "creaegis",
    "inflexor", "speciale invest", "endiya", "ideaspring", "java capital", "riverwalk",
    "upgrad", "physicswallah", "indigo", "utkarsh", "enrission", "unicorn india ventures",
    "iit", "iim", "startup india", "mumbai angels", "chennai angels", "hyderabad angels",
    "dsp", "kwality wall",
]

FOREIGN_SUFFIX_RE = re.compile(r"\b(inc|llc|gmbh|pte|plc|ag|s\.?a\.?|b\.?v\.?|k\.?k\.?|corp|n\.?v\.?|oy|ab)\.?$", re.I)
INDIAN_SUFFIX_RE = re.compile(r"\b(pvt\.?|private limited|india limited|india ltd)\b", re.I)


def _place_origin(word: str) -> tuple[Optional[str], str]:
    w = word.strip().lower()
    if w in INDIAN_PLACES:
        return "India", "India"
    if w in FOREIGN_PLACES:
        return "Foreign", FOREIGN_PLACES[w]
    return None, ""


def _lookup_known(name: str) -> tuple[Optional[str], str]:
    low = name.lower()
    for indian in KNOWN_INDIAN:
        if re.search(rf"\b{re.escape(indian)}\b", low):
            return "India", "India"
    for foreign, country in KNOWN_FOREIGN.items():
        if re.search(rf"\b{re.escape(foreign)}\b", low):
            return "Foreign", country
    if INDIAN_SUFFIX_RE.search(name):
        return "India", "India"
    if FOREIGN_SUFFIX_RE.search(name):
        return "Foreign", ""
    return None, ""


# ---------------------------------------------------------------- entity cleanup

DESCRIPTOR_RE = re.compile(
    r"^(?:(?:the|a|an)\s+)?(?P<place>[A-Z][\w.&' -]*?)-(?:based|headquartered|born|origin)\s+", re.I
)
POSSESSIVE_RE = re.compile(r"^(?P<place>[A-Z][\w.]*(?:\s[A-Z][\w.]*)?)['’]s\s+")
_GENERIC_WORDS = (
    r"startup|start-up|firm|company|platform|maker|brand|unicorn|giant|major|player|provider|"
    r"marketplace|app|lender|nbfc|bank|insurer|operator|developer|manufacturer|chain|fund|investor|"
    r"conglomerate|group|automaker|carmaker|retailer|conglomerate|pharma|drugmaker|telco"
)
# "Indian healthtech firm X", "German firm X": a place word, a few words, then a generic noun.
NATIONALITY_RE = re.compile(
    rf"^(?P<place>[A-Z][\w.]*(?:\s[A-Z][\w.]*)?)\s+(?:[\w-]+\s+){{0,3}}?(?i:{_GENERIC_WORDS})\s+(?=\w)",
)
LEADING_NOISE = re.compile(
    r"^(?:\[[^\]]{1,30}\]\s*|(?:exclusive|breaking|funding alert|funding|update|report|reports?)\s*[:|-]\s*)+",
    re.I,
)
# Descriptive words that often precede the actual name ("fintech startup Acme").
GENERIC_PREFIX = re.compile(
    rf"^(?:(?:the|a|an)\s+)?(?:[\w-]+\s+){{0,3}}?(?:{_GENERIC_WORDS})\s+(?=(?-i:[A-Z0-9]))",
    re.I,
)
TRAILING_NOISE = re.compile(
    r"(?:,?\s+(?:and|&)\s+others?|,?\s+among others|,?\s+existing investors?|"
    r"\s+in (?:its |a )?(?:seed|pre-seed|pre-series|series|bridge|funding|growth|extended|maiden).*|"
    r"\s+(?:to|for)\s+(?:expand|scale|fuel|boost|strengthen|build|grow|enter|launch|accelerate|develop).*|"
    r"\s+for\s+(?:US\s?\$|USD|\$|Rs\.?|INR|₹).*|\s+at\s+(?:an?\s+)?(?:[\w.,₹$]+\s+){0,4}valuation.*|\s+in\s+(?:a\s+)?(?:deal|round).*)$",
    re.I,
)


@dataclass
class Entity:
    name: str
    role: str
    origin: str = "Unknown"  # India | Foreign | Unknown
    country: str = ""

    def as_dict(self) -> dict:
        return {"name": self.name, "role": self.role, "origin": self.origin, "country": self.country}


def _strip_amounts(text: str) -> str:
    text = AMOUNT_RE.sub("", text)
    return AMOUNT_WORDS_RE.sub("", text)


def split_safe(text: str) -> bool:
    """Names rarely contain commas; 'TaskGenie, creator of hiRobin' keeps only the name."""
    return "," not in text


def _clean_name(raw: str) -> tuple[str, Optional[str], str]:
    """Return (name, origin, country) after removing descriptors around a name."""
    text = LEADING_NOISE.sub("", raw.strip())
    text = TRAILING_NOISE.sub("", text)
    text = TRAILING_NOISE.sub("", _strip_amounts(text))
    if not split_safe(text):
        text = text.split(",")[0]
    origin, country = None, ""
    m = DESCRIPTOR_RE.match(text)
    if m:
        origin, country = _place_origin(m.group("place"))
        text = text[m.end():]
    m = POSSESSIVE_RE.match(text)
    if m and _place_origin(m.group("place"))[0]:  # "Japan's Suzuki", but not "Byju's"
        origin, country = _place_origin(m.group("place"))
        text = text[m.end():]
    m = NATIONALITY_RE.match(text)
    if m:
        place_origin, place_country = _place_origin(m.group("place"))
        if place_origin:
            origin, country = place_origin, place_country
            text = text[m.end():]
    text = GENERIC_PREFIX.sub("", text)
    if origin is None and text.split(" ")[0].lower() in ("india", "indian"):
        origin, country = "India", "India"
    text = re.sub(r"\s+", " ", text).strip(" ,.;:-'\"‘’“”")
    return text, origin, country


def _split_names(raw: str) -> list[str]:
    parts = re.split(r",\s*|\s+(?:and|&)\s+|\s+with participation from\s+|\s+along with\s+", raw)
    return [p for p in (s.strip() for s in parts) if p]


def _make_entities(raw: str, role: str, split: bool = False) -> list[Entity]:
    entities = []
    for piece in (_split_names(raw) if split else [raw]):
        name, origin, country = _clean_name(piece)
        if not name or len(name) > 80 or len(name.split()) > 8:
            continue
        if name.lower() in {"others", "existing investors", "investors", "angel investors", "angels"}:
            continue
        if origin is None:
            origin, country = _lookup_known(name)
        entities.append(Entity(name=name, role=role, origin=origin or "Unknown", country=country))
    return entities


# ---------------------------------------------------------------- headline patterns

RAISE_VERBS = r"(?:raises|raised|secures|secured|bags|bagged|gets|got|nets|netted|closes|closed|lands|mops up|garners|receives|picks up|scoops up)"
ACQUIRE_VERBS = r"(?:acquires|acquired|to acquire|buys|bought|to buy|snaps up|picks up|takes over|to take over|completes acquisition of|completes the acquisition of)"
INVEST_VERBS = r"(?:invests|invested|to invest|pumps|infuses|commits|injects|backs|leads)"
STAKE = r"(?:(?:a\s+)?(?:majority|minority|controlling|strategic|significant|\d+(?:\.\d+)?\s?%|\d+(?:\.\d+)?\s?per\s?cent)\s+)?stake\s+in\s+"

PATTERNS = [
    ("funding", re.compile(rf"^(?P<target>.+?)\s+{RAISE_VERBS}\b.*?\b(?:from|led by|backed by|co-led by)\s+(?P<investors>.+)$", re.I)),
    ("funding", re.compile(rf"^(?P<investors>.+?)\s+(?:leads|led)\s+.*?\b(?:round|investment|funding)\s+in\s+(?P<target>.+)$", re.I)),
    ("acquisition", re.compile(rf"^(?P<acquirer>.+?)\s+{ACQUIRE_VERBS}\s+(?:{STAKE})?(?P<target>.+?)(?:\s+for\s+.*|\s+in\s+.*deal.*)?$", re.I)),
    ("investment", re.compile(rf"^(?P<investors>.+?)\s+{INVEST_VERBS}\b.*?\bin\s+(?P<target>.+?)$", re.I)),
    ("funding", re.compile(rf"^(?P<target>.+?)\s+{RAISE_VERBS}\b", re.I)),
    ("joint venture", re.compile(r"^(?P<a>.+?)\s+(?:and|&|,)\s+(?P<b>.+?)\s+(?:form|forms|to form|announce|sign|ink)s?\s+(?:a\s+)?(?:joint venture|jv)\b", re.I)),
]

LED_BY_RE = re.compile(
    r"\b(?:led by|co-led by|backed by|from investors?(?: including)?|with participation from)\s+"
    r"(?P<investors>[A-Z][^.;:()]{2,160}?)(?=\.|;|,\s+(?:with|along|which|who|the company|it)\b|\s+(?:to|for)\s|$)",
)

FDI_TERMS = re.compile(r"\bFDI\b|foreign direct investment|foreign investment|foreign investor|inbound investment", re.I)
ODI_TERMS = re.compile(
    r"\bODI\b|overseas direct investment|outward (?:direct )?investment|overseas investment|"
    r"overseas acquisition|outbound investment|global acquisition|international acquisition|"
    r"acquires? (?:a |an )?(?:[A-Z][\w-]*\s)?(?:US|UK|German|Japanese|European|American|Singapore|Dubai|Australian|Canadian)[- ]based",
    re.I,
)
DEAL_TERMS = re.compile(
    r"\b(?:raises?|raised|funding|fund ?raise|invest(?:s|ed|ing|ment|ments)?|acqui(?:re|res|red|sition|sitions)|"
    r"stake|buyout|merger|merges?|joint venture|JV|FDI|ODI|series [a-f]|seed round|pre-series|"
    r"pre-seed|bridge round|backs|infuses?|pumps?|secures?|bags?)\b",
    re.I,
)


STRONG_DEAL_TERMS = re.compile(
    r"\b(?:rais\w*|funding|fund|round|invest\w*|acqui\w*|stake|buyout|merg\w*|joint venture|JV|"
    r"backs|backed|infus\w*|pumps?|FDI|ODI|seed|series)\b",
    re.I,
)
# Headlines that mention money but are not a new investment deal.
NOISE_TERMS = re.compile(
    r"\b(?:IPO|DRHP|shuts? down|shutting down|layoffs?|this week|weekly|roundup|decoding|explains?|"
    r"files? for|listing|share price|stock|Q[1-4] results|revenue|loss|profit)\b",
    re.I,
)


UNDISCLOSED_RE = re.compile(r"\bundisclosed\b|\bnot disclosed\b|\bdid not disclose\b", re.I)


def is_candidate(title: str, summary: str = "") -> bool:
    """Cheap pre-check before downloading an article."""
    return bool(DEAL_TERMS.search(f"{title} {summary}"))


# ---------------------------------------------------------------- result

@dataclass
class Extraction:
    relevant: bool
    direction: str  # FDI | ODI | Domestic | Unclear
    deal_type: str
    entities: list[dict] = field(default_factory=list)
    amount_text: str = ""
    amount_usd_m: Optional[float] = None
    amount_inr_cr: Optional[float] = None
    summary: str = ""
    extractor: str = "rules"
    state: Optional[str] = None  # Indian state / UT the deal is geo-tagged to
    city: Optional[str] = None


def make_summary(description: str, paragraphs: list[str], fallback: str = "", max_chars: int = 320) -> str:
    """A two-sentence summary taken from the article's own description or first paragraph."""
    description = re.sub(r"(?<=[.!?])\s+[A-Z][a-z]+$", "", (description or "").strip())  # "... . News"
    looks_cut = bool(description) and not re.search(r"[.!?\"”’'…)]$", description)
    if paragraphs and (len(description) < 60 or looks_cut):
        source = paragraphs[0]
    else:
        source = description or fallback
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9₹$\"“])", source.strip())
    summary = " ".join(sentences[:2]).strip()
    if len(summary) > max_chars:
        summary = summary[: max_chars - 1].rsplit(" ", 1)[0] + "…"
    return summary


def _origin_from_context(entity: Entity, context: str) -> None:
    """Look for '<Place>-based <Name>' anywhere in the article text."""
    if entity.origin != "Unknown" or not entity.name:
        return
    first_word = re.escape(entity.name.split()[0])
    m = re.search(
        rf"(?P<place>[A-Z][\w.' ]{{1,25}}?)-(?:based|headquartered)\s+(?:[\w-]+\s+){{0,4}}?{first_word}\b",
        context,
    )
    if not m:
        return
    words = m.group("place").split()
    # Try "New Delhi", then "Delhi" etc. so leading words of a sentence don't matter.
    for size in (3, 2, 1):
        origin, country = _place_origin(" ".join(words[-size:]))
        if origin:
            entity.origin, entity.country = origin, country
            return


def _parse_title(title: str) -> tuple[str, list[Entity]]:
    for deal_type, pattern in PATTERNS:
        m = pattern.search(title)
        if not m:
            continue
        groups = m.groupdict()
        entities: list[Entity] = []
        if deal_type == "joint venture":
            entities += _make_entities(groups["a"], "partner")
            entities += _make_entities(groups["b"], "partner")
        elif deal_type == "acquisition":
            entities += _make_entities(groups["acquirer"], "acquirer")
            entities += _make_entities(groups["target"], "target")
        else:
            if groups.get("target"):
                entities += _make_entities(groups["target"], "investee")
            if groups.get("investors"):
                entities += _make_entities(groups["investors"], "investor", split=True)
        if entities:
            return deal_type, entities
    return "other", []


def classify_direction(entities: list[Entity], text: str, deal_type: str) -> str:
    buyers = [e for e in entities if e.role in ("investor", "acquirer")]
    targets = [e for e in entities if e.role in ("investee", "target")]
    partners = [e for e in entities if e.role == "partner"]

    buyer_foreign = any(e.origin == "Foreign" for e in buyers)
    buyer_indian = any(e.origin == "India" for e in buyers)
    target_foreign = any(e.origin == "Foreign" for e in targets)
    target_indian = any(e.origin == "India" for e in targets)

    if buyer_indian and target_foreign and not buyer_foreign:
        return "ODI"
    if buyer_foreign and not target_foreign:
        return "FDI"
    if partners and {e.origin for e in partners} >= {"India", "Foreign"}:
        return "FDI"
    if ODI_TERMS.search(text):
        return "ODI"
    if FDI_TERMS.search(text):
        return "FDI"
    if buyers and targets and all(e.origin == "India" for e in buyers + targets):
        return "Domestic"
    if buyer_indian and target_indian:
        return "Domestic"
    return "Unclear"


def extract(title: str, description: str = "", text: str = "", paragraphs: list[str] | None = None) -> Extraction:
    paragraphs = paragraphs or []
    full_text = "\n".join([title, description, text])
    deal_type, entities = _parse_title(title)

    # Add investors named in the body ("... led by X and Y") if the headline had none.
    if not any(e.role == "investor" for e in entities) and deal_type in ("funding", "investment"):
        m = LED_BY_RE.search(f"{description}\n{text[:3000]}")
        if m:
            entities += _make_entities(m.group("investors"), "investor", split=True)

    for entity in entities:
        _origin_from_context(entity, full_text)
    # A startup raising money in Indian startup news is almost always Indian.
    for entity in entities:
        if entity.role == "investee" and entity.origin == "Unknown" and deal_type == "funding":
            entity.origin, entity.country = "India", "India"

    # De-duplicate by name.
    unique: dict[str, Entity] = {}
    for e in entities:
        unique.setdefault(e.name.lower(), e)
    entities = list(unique.values())

    if UNDISCLOSED_RE.search(f"{title} {description}"):
        amount = parse_amount(title)
    else:
        # Title, then standfirst, then only the first paragraph: amounts deeper in an
        # article are often valuations, earlier rounds or totals, not this deal.
        first_paragraph = paragraphs[0] if paragraphs else text[:600]
        amount = parse_amount(title) or parse_amount(description) or parse_amount(first_paragraph)
    direction = classify_direction(entities, full_text, deal_type)
    state, city = geotag(title, description, text)
    has_deal_signal = bool(DEAL_TERMS.search(title) or DEAL_TERMS.search(description))
    explicit = bool(FDI_TERMS.search(full_text) or ODI_TERMS.search(full_text))
    noise = bool(NOISE_TERMS.search(title))
    relevant = not noise and (
        (direction in ("FDI", "ODI") and (deal_type != "other" or explicit))
        or (has_deal_signal and deal_type != "other" and bool(entities) and bool(STRONG_DEAL_TERMS.search(title)))
    )

    return Extraction(
        relevant=relevant,
        direction=direction,
        deal_type=deal_type if deal_type != "other" else ("policy / approval" if FDI_TERMS.search(full_text) or ODI_TERMS.search(full_text) else "other"),
        entities=[e.as_dict() for e in entities],
        amount_text=amount.text if amount else "",
        amount_usd_m=amount.usd_m if amount else None,
        amount_inr_cr=amount.inr_cr if amount else None,
        summary=make_summary(description, paragraphs, fallback=title),
        extractor="rules",
        state=state,
        city=city,
    )
