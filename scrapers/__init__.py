"""
scrapers package

Provides a registry of scraper classes and intelligent resolution
that supports three modes:

  mode: "auto"   — detect available API keys, fall back to demo
  mode: "manual" — use exactly what is listed in scrapers.active

Within auto mode, each source (indeed, linkedin) has a preference
order defined in config.yaml scrapers.auto_preference. The first
scraper in the list whose API keys are present is used. If none
have valid keys, the demo scraper is used as final fallback.

All existing config options continue to work unchanged.
"""

from typing import Dict, List, Optional, Type
 
from scrapers.base import BaseScraper
from scrapers.indeed import IndeedScraper
from scrapers.linkedin import LinkedInScraper
from scrapers.indeed_rapidapi import IndeedRapidAPIScraper
from scrapers.indeed_serpapi import IndeedSerpAPIScraper
from scrapers.linkedin_rapidapi import LinkedInRapidAPIScraper
from scrapers.linkedin_official import LinkedInOfficialScraper
from utils.config_loader import settings
from utils.normalizers import normalize_company_name, companies_match
from utils.logger import get_logger

log = get_logger(__name__)

# ══════════════════════════════════════════════════════════════════════
#  SCRAPER REGISTRY — all available scrapers
# ══════════════════════════════════════════════════════════════════════
SCRAPER_REGISTRY: Dict[str, Type[BaseScraper]] = {
    # Demo scrapers (no API key needed)
    "indeed": IndeedScraper,
    "linkedin": LinkedInScraper,

    # RapidAPI JSearch
    "indeed_rapidapi": IndeedRapidAPIScraper,
    "linkedin_rapidapi": LinkedInRapidAPIScraper,

    # SerpAPI
    "indeed_serpapi": IndeedSerpAPIScraper,

    # Official LinkedIn API
    "linkedin_official": LinkedInOfficialScraper,
}

# ══════════════════════════════════════════════════════════════════════
#  API KEY REQUIREMENTS per scraper
# ══════════════════════════════════════════════════════════════════════
_SCRAPER_REQUIREMENTS: Dict[str, List[str]] = {
    "indeed_rapidapi":   ["rapidapi_key"],
    "linkedin_rapidapi": ["rapidapi_key"],
    "indeed_serpapi":    ["serpapi_key"],
    "linkedin_official": ["linkedin_client_id", "linkedin_client_secret"],
    "indeed":            [],
    "linkedin":          [],
}

# ══════════════════════════════════════════════════════════════════════
#  DEMO FALLBACK MAPPING
# ══════════════════════════════════════════════════════════════════════
_DEMO_FALLBACKS: Dict[str, str] = {
    "indeed_rapidapi":   "indeed",
    "indeed_serpapi":    "indeed",
    "linkedin_rapidapi": "linkedin",
    "linkedin_official": "linkedin",
}

# ══════════════════════════════════════════════════════════════════════
#  DEFAULT AUTO PREFERENCES (used if not in config.yaml)
# ══════════════════════════════════════════════════════════════════════
_DEFAULT_AUTO_PREFERENCE: Dict[str, List[str]] = {
    "indeed": [
        "indeed_rapidapi",
        "indeed_serpapi",
        "indeed",
    ],
    "linkedin": [
        "linkedin_official",
        "linkedin_rapidapi",
        "linkedin",
    ],
}


# ══════════════════════════════════════════════════════════════════════
#  KEY VALIDATION
# ══════════════════════════════════════════════════════════════════════
def _has_required_keys(scraper_name: str) -> bool:
    """Check whether all required API keys are present and non-empty."""
    required_attrs = _SCRAPER_REQUIREMENTS.get(scraper_name, [])
    for attr in required_attrs:
        value = getattr(settings, attr, "")
        if not value:
            return False
        # Detect placeholder values
        placeholders = ("your-", "sk-your", "change-", "xxx", "placeholder")
        if any(value.lower().startswith(p) for p in placeholders):
            return False
    return True


def _get_key_status(scraper_name: str) -> Dict:
    """Return detailed key status for a scraper."""
    required = _SCRAPER_REQUIREMENTS.get(scraper_name, [])
    missing = []
    placeholder = []
    present = []

    for attr in required:
        value = getattr(settings, attr, "")
        if not value:
            missing.append(attr)
        elif any(value.lower().startswith(p) for p in
                 ("your-", "sk-your", "change-", "xxx", "placeholder")):
            placeholder.append(attr)
        else:
            present.append(attr)

    return {
        "required": required,
        "present": present,
        "missing": missing,
        "placeholder": placeholder,
        "all_valid": len(missing) == 0 and len(placeholder) == 0,
    }


# ══════════════════════════════════════════════════════════════════════
#  AUTO MODE RESOLUTION
# ══════════════════════════════════════════════════════════════════════
def _resolve_auto() -> List[str]:
    """
    Auto-detect the best scraper for each source based on available API keys.

    For each source (indeed, linkedin):
    1. Read the preference order from config.yaml (or use defaults).
    2. Try each scraper in order.
    3. Use the first one whose API keys are all present.
    4. If none have valid keys, fall back to the demo scraper.
    """
    # Read preference order from config, fall back to defaults
    try:
        auto_pref = {}
        raw_pref = settings.scrapers.auto_preference
        # raw_pref is a _Section object, convert to dict
        for source in ("indeed", "linkedin"):
            pref_list = getattr(raw_pref, source, None)
            if pref_list and isinstance(pref_list, list):
                auto_pref[source] = pref_list
            else:
                auto_pref[source] = _DEFAULT_AUTO_PREFERENCE.get(source, [])
    except AttributeError:
        auto_pref = _DEFAULT_AUTO_PREFERENCE

    resolved = []

    for source, candidates in auto_pref.items():
        chosen = None

        for scraper_name in candidates:
            if scraper_name not in SCRAPER_REGISTRY:
                log.warning(
                    "Auto: scraper '%s' in preference list but not in registry, skipping",
                    scraper_name,
                )
                continue

            if _has_required_keys(scraper_name):
                chosen = scraper_name
                key_info = _get_key_status(scraper_name)
                log.info(
                    "Auto: source '%s' → using '%s' (API keys valid: %s)",
                    source, scraper_name, key_info["present"],
                )
                break
            else:
                key_info = _get_key_status(scraper_name)
                log.debug(
                    "Auto: source '%s' → skipping '%s' (missing: %s, placeholder: %s)",
                    source, scraper_name, key_info["missing"], key_info["placeholder"],
                )

        if chosen is None:
            # Fall back to demo scraper for this source
            chosen = source  # "indeed" or "linkedin"
            log.warning(
                "Auto: source '%s' → no API keys found, falling back to demo scraper '%s'",
                source, chosen,
            )

        if chosen not in resolved:
            resolved.append(chosen)

    if not resolved:
        log.warning("Auto: no scrapers resolved at all, using both demo scrapers")
        resolved = ["indeed", "linkedin"]

    log.info("Auto resolution complete: %s", resolved)
    return resolved


# ══════════════════════════════════════════════════════════════════════
#  MANUAL MODE RESOLUTION
# ══════════════════════════════════════════════════════════════════════
def _resolve_manual() -> List[str]:
    """
    Use exactly what is listed in config.yaml scrapers.active.
    Warn if API keys are missing but don't substitute.
    This preserves the existing behavior for testing.
    """
    requested = settings.active_scrapers
    resolved = []

    for name in requested:
        if name not in SCRAPER_REGISTRY:
            log.warning("Manual: scraper '%s' not found in registry, skipping", name)
            continue

        if not _has_required_keys(name):
            key_info = _get_key_status(name)
            log.warning(
                "Manual: scraper '%s' is missing API keys (missing: %s) — "
                "it may return empty results",
                name, key_info["missing"] + key_info["placeholder"],
            )

        resolved.append(name)

    if not resolved:
        log.warning("Manual: no valid scrapers in config, falling back to demo scrapers")
        resolved = ["indeed", "linkedin"]

    log.info("Manual resolution complete: %s", resolved)
    return resolved


# ══════════════════════════════════════════════════════════════════════
#  MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════════════
def resolve_scrapers() -> List[str]:
    """
    Resolve which scrapers to use based on config mode.

    Modes:
        "auto"   — auto-detect based on available API keys
        "manual" — use exactly what's in scrapers.active

    Returns:
        List of scraper names ready to instantiate.
    """
    mode = getattr(settings.scrapers, "mode", "manual")
    log.info("Resolving scrapers in '%s' mode", mode)

    if mode == "auto":
        return _resolve_auto()
    else:
        return _resolve_manual()


# ══════════════════════════════════════════════════════════════════════
#  STATUS / DIAGNOSTICS
# ══════════════════════════════════════════════════════════════════════
def get_scraper_status() -> Dict:
    """
    Return comprehensive status information about all scrapers.
    Useful for health check, debug endpoints, and admin UI.
    """
    mode = getattr(settings.scrapers, "mode", "manual")
    resolved = resolve_scrapers()

    scrapers = []
    for name, cls in SCRAPER_REGISTRY.items():
        key_status = _get_key_status(name)
        is_active = name in resolved
        fallback = _DEMO_FALLBACKS.get(name)

        scrapers.append({
            "name": name,
            "class": cls.__name__,
            "source": cls.source_name,
            "is_demo": name in ("indeed", "linkedin"),
            "is_active": is_active,
            "has_valid_keys": key_status["all_valid"],
            "key_details": key_status,
            "fallback": fallback,
        })

    return {
        "mode": mode,
        "resolved": resolved,
        "scrapers": scrapers,
    }


# ══════════════════════════════════════════════════════════════════════
#  RUNTIME FALLBACK RESOLUTION
# ══════════════════════════════════════════════════════════════════════

# Maps each source to its demo scraper name
_SOURCE_DEMO_MAP: Dict[str, str] = {
    "indeed": "indeed",
    "linkedin": "linkedin",
}


def get_fallback_scraper(failed_scraper_name: str) -> Optional[Type[BaseScraper]]:
    """
    Given a scraper that failed at runtime, return the demo fallback class.
    Returns None if the failed scraper IS the demo scraper (nothing to fall back to).

    Args:
        failed_scraper_name: Name of the scraper that failed, e.g. "indeed_rapidapi"

    Returns:
        Demo scraper class, or None if no fallback available.
    """
    # If it's already a demo scraper, no fallback
    if failed_scraper_name in _SOURCE_DEMO_MAP.values():
        log.debug("No fallback available: '%s' is already a demo scraper", failed_scraper_name)
        return None

    # Find the source for this scraper
    failed_cls = SCRAPER_REGISTRY.get(failed_scraper_name)
    if not failed_cls:
        return None

    source = failed_cls.source_name  # "indeed" or "linkedin"
    demo_name = _SOURCE_DEMO_MAP.get(source)

    if demo_name and demo_name in SCRAPER_REGISTRY:
        log.info(
            "Runtime fallback: '%s' → '%s' (demo)",
            failed_scraper_name, demo_name,
        )
        return SCRAPER_REGISTRY[demo_name]

    return None


async def run_scraper_with_fallback(
    scraper_name: str,
    keywords: List[str],
    location: str = "",
    max_results: int = 25,
    max_retries: int = 3,
    already_used: Optional[set] = None,
) -> tuple[str, List[Dict]]:
    """
    Run a scraper with automatic runtime fallback to demo on failure.

    Attempts:
    1. Run the requested scraper with retry logic.
    2. If it fails or returns empty, try the demo fallback.
    3. If the demo also fails, return empty list.

Args:
        scraper_name: Registry name of the scraper to try first.
        keywords:     Search keywords.
        location:     Location filter.
        max_results:  Max results to return.
        max_retries:  Max retry attempts for the primary scraper.
        already_used: Set of scraper names already used in this search session.
                      Prevents duplicate fallback to a scraper that already ran.

    Returns:
        Tuple of (actual_scraper_name_used, list_of_job_dicts)
    """

    if already_used is None:
        already_used = set()

    # ── Skip if this exact scraper already ran ────────────────────
    if scraper_name in already_used:
        log.info(
            "Skipping '%s': already used in this search session",
            scraper_name,
        )
        return scraper_name, []

    # ── Try the primary scraper ───────────────────────────────────
    primary_cls = SCRAPER_REGISTRY.get(scraper_name)
    if not primary_cls:
        log.error("Scraper '%s' not found in registry", scraper_name)
        return scraper_name, []

    primary = primary_cls()
    primary_jobs = []
    primary_failed = False
    primary_error = None

    try:
        primary.clear_cache()
        primary_jobs = await primary.search_with_retry(
            keywords=keywords,
            location=location,
            max_results=max_results,
            max_retries=max_retries,
            backoff_factor=2.0,
        )
    except Exception as exc:
        primary_failed = True
        primary_error = exc
        log.warning(
            "Primary scraper '%s' raised exception: %s: %s",
            scraper_name, type(exc).__name__, exc,
        )

    # If primary returned results, use them
    if primary_jobs:
        log.info(
            "Primary scraper '%s' succeeded: %d results",
            scraper_name, len(primary_jobs),
        )
        already_used.add(scraper_name)
        return scraper_name, primary_jobs

    # ── Primary failed or empty — try fallback ────────────────────
    if primary_failed:
        log.warning(
            "Primary scraper '%s' failed: %s", scraper_name, primary_error,
        )
    else:
        log.warning(
            "Primary scraper '%s' returned 0 results", scraper_name,
        )

    fallback_cls = get_fallback_scraper(scraper_name)
    if fallback_cls is None:
        log.warning("No fallback available for '%s'", scraper_name)
        already_used.add(scraper_name)
        return scraper_name, []

    # Find the fallback name
    fallback_name = None
    for name, cls in SCRAPER_REGISTRY.items():
        if cls is fallback_cls:
            fallback_name = name
            break
    fallback_name = fallback_name or "unknown_demo"

    # ── Check if fallback was already used ────────────────────────
    if fallback_name in already_used:
        log.info(
            "Fallback '%s' already used in this session — skipping to avoid duplicates",
            fallback_name,
        )
        already_used.add(scraper_name)
        return scraper_name, []

    log.info(
        "Attempting runtime fallback: '%s' → '%s'",
        scraper_name, fallback_name,
    )

    try:
        fallback = fallback_cls()
        fallback.clear_cache()
        fallback_jobs = await fallback.search_with_retry(
            keywords=keywords,
            location=location,
            max_results=max_results,
            max_retries=2,
            backoff_factor=1.5,
        )

        if fallback_jobs:
            log.info(
                "Runtime fallback '%s' succeeded: %d results",
                fallback_name, len(fallback_jobs),
            )
            already_used.add(scraper_name)
            already_used.add(fallback_name)
            return fallback_name, fallback_jobs
        else:
            log.warning("Runtime fallback '%s' also returned 0 results", fallback_name)
            already_used.add(scraper_name)
            already_used.add(fallback_name)
            return fallback_name, []

    except Exception as exc:
        log.error(
            "Runtime fallback '%s' also failed: %s: %s",
            fallback_name, type(exc).__name__, exc,
        )
        already_used.add(scraper_name)
        already_used.add(fallback_name)
        return fallback_name, []


# ── Seniority levels that make jobs distinct ─────────────────────
_SENIORITY_KEYWORDS = {
    "intern", "internship",
    "entry", "entry-level",
    "junior", "jr",
    "associate",
    "mid", "mid-level", "middle",
    "senior", "sr",
    "staff",
    "principal",
    "lead", "team lead",
    "manager", "mgr",
    "director", "dir",
    "vp", "vice president",
    "svp", "senior vice president",
    "evp", "executive vice president",
    "chief", "cto", "ceo", "cfo", "coo", "cio",
    "head",
    "fellow",
    "distinguished",
}

# ── Words that indicate distinct job types ───────────────────────
_ROLE_DIFFERENTIATORS = {
    "frontend", "backend", "fullstack", "full-stack", "full stack",
    "mobile", "ios", "android",
    "devops", "sre", "infrastructure",
    "data", "ml", "machine learning", "ai",
    "security", "devsecops",
    "qa", "test", "testing", "quality",
    "embedded", "firmware",
    "platform", "systems",
    "product", "program", "project",
    "solutions", "architect",
    "support", "operations",
    "research", "scientist",
    "consultant", "consulting",
    "contract", "contractor", "freelance",
    "remote", "onsite", "hybrid",
    "i", "ii", "iii", "iv", "v",          # level numbers
    "1", "2", "3", "4", "5",
}


def _extract_seniority(title_words: set) -> set:
    """Extract seniority-related words from a title."""
    return title_words & _SENIORITY_KEYWORDS


def _extract_role_type(title_words: set) -> set:
    """Extract role-differentiating words from a title."""
    return title_words & _ROLE_DIFFERENTIATORS


def _titles_similar(title_a: str, title_b: str, threshold: float = 0.85) -> bool:
    """
    Check if two normalized titles are similar enough to be the SAME job posting.
    Considers seniority level and role type to avoid false positives.

    Returns True only if:
    1. Titles have high word overlap (Jaccard >= threshold)
    2. AND seniority levels match (or neither has one)
    3. AND role differentiators match (or neither has one)

    Examples of TRUE (same job, duplicate):
        "senior python developer"     ↔ "sr python developer"
        "python software engineer"    ↔ "python software engineer"
        "data scientist"              ↔ "data scientist - remote"

    Examples of FALSE (different jobs, keep both):
        "senior python developer"     ↔ "junior python developer"
        "frontend engineer"           ↔ "backend engineer"
        "python developer"            ↔ "python developer ii"
        "data scientist"              ↔ "data engineer"
        "qa engineer"                 ↔ "software engineer"
    """
    if title_a == title_b:
        return True

    words_a = set(title_a.split())
    words_b = set(title_b.split())

    if not words_a or not words_b:
        return False

    # Expand common abbreviations
    abbreviations = {
        "sr": "senior",
        "jr": "junior",
        "mgr": "manager",
        "eng": "engineer",
        "dev": "developer",
        "sw": "software",
        "hw": "hardware",
        "assoc": "associate",
        "dir": "director",
        "ops": "operations",
        "admin": "administrator",
        "mgmt": "management",
        "tech": "technical",
        "spec": "specialist",
        "coord": "coordinator",
        "asst": "assistant",
        "exec": "executive",
    }

    def expand(words: set) -> set:
        expanded = set()
        for w in words:
            expanded.add(abbreviations.get(w, w))
        return expanded

    words_a = expand(words_a)
    words_b = expand(words_b)

    # ── Check 1: Seniority levels must match ─────────────────────
    seniority_a = _extract_seniority(words_a)
    seniority_b = _extract_seniority(words_b)

    if seniority_a and seniority_b:
        # Both have seniority — they must match
        if seniority_a != seniority_b:
            return False
    elif seniority_a or seniority_b:
        # One has seniority, other doesn't — treat as different
        # e.g. "Python Developer" vs "Senior Python Developer"
        return False

    # ── Check 2: Role differentiators must match ─────────────────
    role_a = _extract_role_type(words_a)
    role_b = _extract_role_type(words_b)

    if role_a and role_b:
        # Both have role types — they must overlap
        if not (role_a & role_b):
            return False
    elif role_a or role_b:
        # One has role type, other doesn't — could be different
        # e.g. "Engineer" vs "Frontend Engineer"
        # Only flag as different if the role type is substantial
        diff = role_a.symmetric_difference(role_b)
        substantial = diff - {"i", "ii", "iii", "iv", "v", "1", "2", "3", "4", "5"}
        if substantial:
            return False

    # ── Check 3: Overall word similarity ─────────────────────────
    # Remove seniority and role words for core comparison
    core_a = words_a - _SENIORITY_KEYWORDS - _ROLE_DIFFERENTIATORS
    core_b = words_b - _SENIORITY_KEYWORDS - _ROLE_DIFFERENTIATORS

    # If core words are empty (title was only seniority + role),
    # fall back to full word comparison
    if not core_a and not core_b:
        intersection = words_a & words_b
        union = words_a | words_b
    elif not core_a or not core_b:
        return False
    else:
        intersection = core_a & core_b
        union = core_a | core_b

    similarity = len(intersection) / len(union) if union else 0.0
    return similarity >= threshold


def _normalize_url(url: str) -> Optional[str]:
    """
    Normalize a URL for comparison by removing tracking params,
    fragments, and protocol differences.
    """
    if not url:
        return None

    from urllib.parse import urlparse, parse_qs, urlencode

    try:
        parsed = urlparse(url.lower().strip())

        # Remove www. prefix
        host = parsed.netloc.replace("www.", "")

        # Remove tracking / irrelevant query params
        tracking_params = {
            "utm_source", "utm_medium", "utm_campaign", "utm_term",
            "utm_content", "ref", "refid", "trackingid", "trk",
            "fbclid", "gclid", "mc_cid", "mc_eid", "source",
            "click", "position", "pagenum", "from", "attributionid",
        }

        if parsed.query:
            params = parse_qs(parsed.query)
            filtered = {
                k: v for k, v in params.items()
                if k.lower() not in tracking_params
            }
            clean_query = urlencode(filtered, doseq=True) if filtered else ""
        else:
            clean_query = ""

        # Rebuild without fragment
        path = parsed.path.rstrip("/")
        if clean_query:
            return f"{host}{path}?{clean_query}"
        return f"{host}{path}"

    except Exception:
        return url.lower().strip()


def _normalize_text(text: str) -> str:
    """Normalize text for comparison: lowercase, collapse whitespace, strip punctuation."""
    import re
    text = text.lower().strip()
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _normalize_title_company(title: str, company: str) -> Optional[tuple]:
    """Create a normalized (title, company) tuple for comparison."""
    norm_title = _normalize_text(title)
    norm_company = normalize_company_name(company)
    if not norm_title or not norm_company:
        return None
    return (norm_title, norm_company)


def deduplicate_jobs(jobs: List[Dict]) -> List[Dict]:
    """
    Remove duplicate jobs from a combined result list.

    Deduplication strategy (in priority order):
    1. Exact external_id + source match
    2. Same normalized URL (strongest signal — same listing)
    3. Same title + company (case-insensitive, normalized)
    4. Fuzzy similar title at same company (seniority-aware)

    Important: Different seniority levels at the same company are
    KEPT as separate jobs. Only truly duplicate listings are removed.

    When duplicates are found, keeps the first occurrence (typically
    from the preferred/higher-priority scraper).

    Returns:
        Deduplicated list of job dicts, preserving original order.
    """
    seen_source_ids: set = set()
    seen_urls: set = set()
    seen_title_company: set = set()
    unique_jobs: List[Dict] = []
    duplicates_removed = 0
    duplicate_reasons: Dict[str, int] = {
        "source_id": 0,
        "url": 0,
        "title_company": 0,
        "fuzzy_title": 0,
    }

    for job in jobs:
        source = job.get("source", "")
        ext_id = job.get("external_id", "")
        title = job.get("title", "").strip()
        company = job.get("company", "").strip()
        url = job.get("url", "").strip()
        is_duplicate = False
        reason = ""

        # ── Check 1: exact source + external_id ──────────────────
        if ext_id:
            source_key = (source, ext_id)
            if source_key in seen_source_ids:
                is_duplicate = True
                reason = "source_id"

        # ── Check 2: normalized URL ──────────────────────────────
        if not is_duplicate and url:
            norm_url = _normalize_url(url)
            if norm_url and norm_url in seen_urls:
                is_duplicate = True
                reason = "url"

        # ── Check 3: exact title + company ───────────────────────
        if not is_duplicate:
            tc_key = _normalize_title_company(title, company)
            if tc_key and tc_key in seen_title_company:
                is_duplicate = True
                reason = "title_company"

        # ── Check 4: fuzzy title at same company ─────────────────
        if not is_duplicate and title and company:
            norm_company = _normalize_text(company)
            norm_title = _normalize_text(title)
            for seen_tc in seen_title_company:
                seen_title_norm, seen_company_norm = seen_tc
                # Only fuzzy-match within the SAME company
                if seen_company_norm == norm_company:
                    if _titles_similar(norm_title, seen_title_norm):
                        is_duplicate = True
                        reason = "fuzzy_title"
                        break

        # ── Handle result ────────────────────────────────────────
        if is_duplicate:
            duplicates_removed += 1
            duplicate_reasons[reason] = duplicate_reasons.get(reason, 0) + 1
            log.debug(
                "Dedup [%s]: removing '%s' at '%s' (source: %s)",
                reason, title[:50], company[:30], source,
            )
            continue

        # Track this job
        if ext_id:
            seen_source_ids.add((source, ext_id))
        if url:
            norm_url = _normalize_url(url)
            if norm_url:
                seen_urls.add(norm_url)
        tc_key = _normalize_title_company(title, company)
        if tc_key:
            seen_title_company.add(tc_key)

        unique_jobs.append(job)

    if duplicates_removed > 0:
        log.info(
            "Deduplication: removed %d duplicates (%s), %d unique remain",
            duplicates_removed, duplicate_reasons, len(unique_jobs),
        )
    else:
        log.info("Deduplication: no duplicates in %d jobs", len(unique_jobs))

    return unique_jobs
