"""Deterministic normalisers. Numbers come from code, never from the LLM.

Handles Pakistani SMB messiness: "4.5k", "Rs. 1,200/-", "do carton", "derh sau",
"1 darjan", "Rasheed bhai" vs "Rashid", "0300-1234567" vs "+92 300 1234567".
"""
from __future__ import annotations

import re
from functools import lru_cache
from datetime import date, datetime
from difflib import SequenceMatcher

# ---------------------------------------------------------------- numbers
URDU_NUMBERS = {
    "aadha": 0.5, "adha": 0.5, "paune": 0.75, "ek": 1, "aik": 1, "do": 2, "teen": 3, "tin": 3,
    "char": 4, "chaar": 4, "panch": 5, "paanch": 5, "chay": 6, "chhe": 6, "chhay": 6, "che": 6,
    "saat": 7, "sat": 7, "aath": 8, "ath": 8, "nau": 9, "no": 9, "das": 10, "dus": 10,
    "gyarah": 11, "barah": 12, "baara": 12, "pandrah": 15, "bees": 20, "bis": 20, "pachees": 25,
    "tees": 30, "chalees": 40, "pachas": 50, "pachaas": 50, "derh": 1.5, "dedh": 1.5, "dhai": 2.5,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "twelve": 12, "twenty": 20, "fifty": 50, "hundred": 100,
}
MULTIPLIERS = {"sau": 100, "so": 100, "hazar": 1000, "hazaar": 1000, "hazār": 1000, "k": 1000,
               "thousand": 1000, "lakh": 100_000, "lac": 100_000, "lacs": 100_000, "lakhs": 100_000,
               "crore": 10_000_000, "karor": 10_000_000}

_NUM_RE = re.compile(r"(?i)(?:rs\.?|pkr|rupay|rupees?)?\s*(-?\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lac|lacs|lakhs|hazar|hazaar|thousand|crore)?\b")


def parse_number(text: str | float | int | None) -> float | None:
    """Parse a messy amount/quantity. Returns None if nothing numeric is present."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).strip().lower().replace("/-", "").replace("rs.", "").replace("rs", " ")
    if not s:
        return None
    m = _NUM_RE.search(s)
    if m:
        val = float(m.group(1).replace(",", ""))
        mult = m.group(2)
        if mult:
            val *= MULTIPLIERS[mult.lower()]
        return val
    # word numbers: "derh sau", "do hazar", "paanch"
    total, current, found = 0.0, 0.0, False
    for tok in re.findall(r"[a-zā]+", s):
        if tok in URDU_NUMBERS:
            current += URDU_NUMBERS[tok]; found = True
        elif tok in MULTIPLIERS and found:
            current = (current or 1) * MULTIPLIERS[tok]
            if MULTIPLIERS[tok] >= 1000:
                total += current; current = 0
    if found:
        return total + current
    return None


# ---------------------------------------------------------------- units
UNIT_SYNONYMS = {
    "carton": ["carton", "cartons", "ctn", "ctns", "crtn", "cartan", "kartan", "peti", "petti", "dabba bara"],
    "pcs": ["pcs", "pc", "tin", "tins", "bottle", "bottles", "piece", "pieces", "adad", "nag", "unit", "units", "nos", "packet", "packets", "pkt",
            "coil", "coils", "roll", "rolls", "set", "sets"],
    "kg": ["kg", "kgs", "kilo", "kilos", "kilogram", "kg."],
    "dozen": ["dozen", "dzn", "darjan", "darjen", "drjn"],
    "litre": ["litre", "liter", "ltr", "l", "litre."],
    "bag": ["bag", "bags", "bori", "boriyan", "sack"],
    "box": ["box", "boxes", "dabba", "dibba"],
}
_UNIT_LOOKUP = {syn: canon for canon, syns in UNIT_SYNONYMS.items() for syn in syns}


def normalize_unit(text: str | None) -> str | None:
    if not text:
        return None
    t = str(text).strip().lower().rstrip(".")
    return _UNIT_LOOKUP.get(t)


_QTY_UNIT_RE = re.compile(r"(?i)^\s*([\d.,]+|[a-z]+(?:\s+[a-z]+)?)\s*([a-z.]+)?\s*$")


def parse_qty_unit(text: str | float | int | None, default_unit: str = "pcs") -> tuple[float | None, str]:
    """'2 ctn' -> (2, carton); 'do carton' -> (2, carton); '1 darjan' -> (1, dozen); 12 -> (12, pcs)."""
    if text is None or text == "":
        return None, default_unit
    if isinstance(text, (int, float)):
        return float(text), default_unit
    s = str(text).strip().lower()
    words = s.split()
    unit = default_unit
    if words and normalize_unit(words[-1]):
        unit = normalize_unit(words[-1]) or default_unit
        s = " ".join(words[:-1])
    else:
        m = re.match(r"^([\d.,]+)\s*([a-z.]+)$", s)
        if m and normalize_unit(m.group(2)):
            unit = normalize_unit(m.group(2)) or default_unit
            s = m.group(1)
    return parse_number(s), unit


# ---------------------------------------------------------------- names
HONORIFICS = {"bhai", "bhae", "bhaijan", "sahab", "sahib", "saab", "sb", "sab", "ji", "jee", "seth",
              "chacha", "chachu", "mamu", "baji", "bhabhi", "uncle", "aunty", "mr", "mrs", "haji",
              "hajji", "janab", "mian", "miyan", "shb", "sahb"}
TRAILING_HONORIFICS = {"bhai", "bhae", "bhaijan", "sahab", "sahib", "saab", "sb", "sab", "ji", "jee", "shb", "sahb", "seth"}
_STORE_WORDS = {"store", "stores", "traders", "trader", "mart", "shop", "dukan", "general", "kiryana",
                "karyana", "co", "company", "and", "&", "sons", "enterprises", "brothers", "bros"}


def clean_display_name(name: str) -> str:
    """Title-case, collapse spaces, drop honorifics for display (aliases keep originals)."""
    toks = [t for t in re.split(r"\s+", name.strip()) if t]
    core = list(toks)
    while len(core) > 1 and core[-1].lower().strip(".,()") in TRAILING_HONORIFICS:
        core.pop()  # "Rashid bhai" -> "Rashid"; "Haji Akram & Sons" keeps "Haji"
    while len(core) > 1 and core[0].lower().strip(".,") in {"mr", "mrs", "janab"}:
        core.pop(0)
    return " ".join(w if w.isupper() and len(w) <= 4 else w.capitalize() for w in core)


@lru_cache(maxsize=200_000)
def phonetic_key(name: str) -> str:
    """Roman-Urdu tolerant key: Rasheed/Rashid/Rasheeed -> rashid; Muhammad/Mohammad/Muhammed -> mhmd."""
    s = name.lower()
    s = re.sub(r"[^a-z\s]", " ", s)
    toks = [t for t in s.split() if t not in HONORIFICS]
    out = []
    for t in toks:
        t = t.replace("ph", "f").replace("kh", "k").replace("gh", "g").replace("q", "k")
        t = t.replace("ee", "i").replace("oo", "u").replace("ou", "u").replace("w", "v")
        t = re.sub(r"(.)\1+", r"\1", t)  # collapse repeats
        # drop vowels except the first letter -> consonant skeleton
        t = t[0] + re.sub(r"[aeiouy]", "", t[1:]) if t else t
        out.append(t)
    return " ".join(out)


def name_similarity(a: str, b: str) -> float:
    """0..1 similarity combining skeleton match and character ratio (deterministic)."""
    ka, kb = phonetic_key(a), phonetic_key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 0.97
    core_a = " ".join(t for t in ka.split() if t not in _STORE_WORDS)
    core_b = " ".join(t for t in kb.split() if t not in _STORE_WORDS)
    ratio = SequenceMatcher(None, ka, kb).ratio()
    core_ratio = SequenceMatcher(None, core_a, core_b).ratio() if core_a and core_b else 0
    # one name is a prefix of the other ("Rashid" vs "Rashid Kiryana Store")
    ta, tb = ka.split(), kb.split()
    prefix = 0.9 if (ta and tb and (ta[: len(tb)] == tb or tb[: len(ta)] == ta)) else 0
    return round(max(ratio, core_ratio * 0.95, prefix), 3)


# ---------------------------------------------------------------- phones
def normalize_phone(text: str | None) -> str | None:
    if not text:
        return None
    digits = re.sub(r"\D", "", str(text))
    if digits.startswith("0092"):
        digits = digits[2:]
    if digits.startswith("92") and len(digits) == 12:
        return "+" + digits
    if digits.startswith("03") and len(digits) == 11:
        return "+92" + digits[1:]
    if digits.startswith("3") and len(digits) == 10:
        return "+92" + digits
    return None


def mask_phone(phone: str | None) -> str:
    if not phone:
        return ""
    return phone[:-7] + "*****" + phone[-2:]


# ---------------------------------------------------------------- dates
_DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d-%m-%y", "%d.%m.%Y", "%m/%d/%Y",
                 "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y", "%b %d, %Y"]


def parse_date(value: object, default: str | None = None) -> str | None:
    if value is None or value == "":
        return default
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return default
