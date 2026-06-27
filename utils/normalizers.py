"""
normalizers.py
Text normalization utilities for company names, job titles, and URLs.
Used by deduplication and matching logic.
"""

import re
from typing import Dict, Optional, Set

from utils.logger import get_logger

log = get_logger(__name__)

# ══════════════════════════════════════════════════════════════════════
#  COMPANY NAME NORMALIZATION
# ══════════════════════════════════════════════════════════════════════

# Legal suffixes to strip (order matters — longer first)
_LEGAL_SUFFIXES = [
    "incorporated",
    "corporation",
    "limited liability company",
    "limited liability partnership",
    "limited partnership",
    "professional corporation",
    "public limited company",
    "private limited",
    "holdings",
    "group",
    "enterprises",
    "solutions",
    "technologies",
    "international",
    "worldwide",
    "global",
    "company",
    "limited",
    "partners",
    "services",
    "consulting",
    "corp",
    "inc",
    "llc",
    "llp",
    "ltd",
    "plc",
    "pvt",
    "gmbh",
    "ag",
    "sa",
    "sarl",
    "bv",
    "nv",
    "pty",
    "co",
    "lp",
    "pc",
]

# Known parent/subsidiary mappings
_COMPANY_ALIASES: Dict[str, str] = {
    "alphabet": "google",
    "alphabet inc": "google",
    "google llc": "google",
    "google inc": "google",
    "google cloud": "google",
    "google deepmind": "google",
    "deepmind": "google",
    "waymo": "google",
    "youtube": "google",
    "verily": "google",
    "x development": "google",

    "meta": "meta",
    "meta platforms": "meta",
    "facebook": "meta",
    "facebook inc": "meta",
    "instagram": "meta",
    "whatsapp": "meta",
    "oculus": "meta",
    "reality labs": "meta",

    "amazon": "amazon",
    "amazon web services": "amazon",
    "aws": "amazon",
    "amazon com": "amazon",
    "whole foods": "amazon",
    "twitch": "amazon",
    "ring": "amazon",
    "audible": "amazon",

    "microsoft": "microsoft",
    "microsoft corporation": "microsoft",
    "msft": "microsoft",
    "linkedin": "microsoft",
    "github": "microsoft",
    "azure": "microsoft",
    "nuance": "microsoft",
    "activision blizzard": "microsoft",

    "apple": "apple",
    "apple inc": "apple",

    "tesla": "tesla",
    "tesla inc": "tesla",
    "tesla motors": "tesla",

    "ibm": "ibm",
    "ibm corporation": "ibm",
    "international business machines": "ibm",
    "red hat": "ibm",

    "oracle": "oracle",
    "oracle corporation": "oracle",

    "salesforce": "salesforce",
    "salesforce inc": "salesforce",
    "slack": "salesforce",
    "tableau": "salesforce",
    "mulesoft": "salesforce",

    "netflix": "netflix",
    "netflix inc": "netflix",

    "uber": "uber",
    "uber technologies": "uber",
    "uber eats": "uber",

    "airbnb": "airbnb",
    "airbnb inc": "airbnb",

    "twitter": "x",
    "twitter inc": "x",
    "x corp": "x",

    "snap": "snap",
    "snap inc": "snap",
    "snapchat": "snap",

    "cisco": "cisco",
    "cisco systems": "cisco",

    "intel": "intel",
    "intel corporation": "intel",

    "adobe": "adobe",
    "adobe inc": "adobe",
    "adobe systems": "adobe",

    "spotify": "spotify",
    "spotify ab": "spotify",
    "spotify technology": "spotify",

    "paypal": "paypal",
    "paypal holdings": "paypal",
    "venmo": "paypal",

    "stripe": "stripe",
    "stripe inc": "stripe",

    "databricks": "databricks",
    "databricks inc": "databricks",

    "snowflake": "snowflake",
    "snowflake inc": "snowflake",
    "snowflake computing": "snowflake",

    "palantir": "palantir",
    "palantir technologies": "palantir",

    "accenture": "accenture",
    "accenture plc": "accenture",
    "accenture federal": "accenture",

    "deloitte": "deloitte",
    "deloitte consulting": "deloitte",
    "deloitte touche tohmatsu": "deloitte",
    "deloitte digital": "deloitte",

    "mckinsey": "mckinsey",
    "mckinsey company": "mckinsey",
    "mckinsey and company": "mckinsey",

    "jpmorgan": "jpmorgan",
    "jpmorgan chase": "jpmorgan",
    "jp morgan": "jpmorgan",
    "jp morgan chase": "jpmorgan",
    "chase": "jpmorgan",

    "goldman sachs": "goldman sachs",
    "goldman sachs group": "goldman sachs",
    "gs": "goldman sachs",

    "morgan stanley": "morgan stanley",
    "e trade": "morgan stanley",
}


def _strip_punctuation(text: str) -> str:
    """Remove common punctuation from company names."""
    text = re.sub(r"[.,;:!?\"'(){}[\]]+", " ", text)
    text = re.sub(r"\s*&\s*", " and ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _strip_legal_suffixes(text: str) -> str:
    """Remove legal entity suffixes from company name."""
    words = text.split()
    if not words:
        return text

    changed = True
    while changed and len(words) > 1:
        changed = False
        for suffix in _LEGAL_SUFFIXES:
            suffix_words = suffix.split()
            suffix_len = len(suffix_words)
            if len(words) > suffix_len:
                tail = " ".join(words[-suffix_len:])
                if tail == suffix:
                    words = words[:-suffix_len]
                    changed = True
                    break

    return " ".join(words).strip()


def normalize_company_name(name: str) -> str:
    """
    Normalize a company name for comparison purposes.

    Steps:
    1. Lowercase and strip whitespace.
    2. Remove punctuation.
    3. Remove legal suffixes (Inc, LLC, Ltd, etc.).
    4. Check known alias table for parent/subsidiary mapping.
    5. Collapse whitespace.

    Examples:
        "Google LLC"              → "google"
        "Google, Inc."            → "google"
        "Alphabet/Google"         → "google"
        "Meta Platforms, Inc."    → "meta"
        "Amazon Web Services"     → "amazon"
        "Unknown Startup LLC"     → "unknown startup"
    """
    if not name:
        return ""

    # Step 1: lowercase and strip
    normalized = name.lower().strip()

    # Step 2: handle slash-separated names
    if "/" in normalized:
        parts = [p.strip() for p in normalized.split("/") if p.strip()]
        for part in reversed(parts):
            clean_part = _strip_punctuation(part)
            clean_part = _strip_legal_suffixes(clean_part)
            if clean_part in _COMPANY_ALIASES:
                return _COMPANY_ALIASES[clean_part]
        normalized = parts[-1] if parts else normalized

    # Step 3: remove punctuation
    normalized = _strip_punctuation(normalized)

    # Step 4: remove legal suffixes
    normalized = _strip_legal_suffixes(normalized)

    # Step 5: check alias table
    if normalized in _COMPANY_ALIASES:
        return _COMPANY_ALIASES[normalized]

    # Try progressively shorter versions
    words = normalized.split()
    for i in range(len(words), 0, -1):
        partial = " ".join(words[:i])
        if partial in _COMPANY_ALIASES:
            return _COMPANY_ALIASES[partial]

    # Step 6: collapse whitespace
    normalized = re.sub(r"\s+", " ", normalized).strip()

    return normalized


def companies_match(name_a: str, name_b: str) -> bool:
    """
    Check if two company names refer to the same organization.

    Examples:
        companies_match("Google LLC", "Google, Inc.")          → True
        companies_match("Alphabet/Google", "Google")           → True
        companies_match("Amazon Web Services", "Amazon")       → True
        companies_match("Meta Platforms", "Facebook Inc")      → True
        companies_match("Google", "Microsoft")                 → False
        companies_match("Acme Corp", "Acme Ltd")               → True
    """
    norm_a = normalize_company_name(name_a)
    norm_b = normalize_company_name(name_b)

    if not norm_a or not norm_b:
        return False

    # Exact match after normalization
    if norm_a == norm_b:
        return True

    # Check if one is a prefix of the other
    if len(norm_a) >= 3 and len(norm_b) >= 3:
        shorter = norm_a if len(norm_a) <= len(norm_b) else norm_b
        longer = norm_b if len(norm_a) <= len(norm_b) else norm_a

        if longer.startswith(shorter + " ") or longer == shorter:
            return True

    return False
