"""
base.py
Abstract base class that every scraper must implement.
Provides shared utilities for ID generation, rate limiting,
response validation, retry logic, and result caching.
"""

import abc
import asyncio
import hashlib
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from utils.config_loader import settings
from utils.logger import get_logger

log = get_logger(__name__)


class ScraperError(Exception):
    """Base exception for scraper failures."""
    pass


class RateLimitError(ScraperError):
    """Raised when API rate limit is hit."""
    pass


class AuthenticationError(ScraperError):
    """Raised when API credentials are invalid or missing."""
    pass


class BaseScraper(abc.ABC):
    """
    Interface and shared utilities for all job scrapers.

    Every concrete scraper must:
    1. Set `source_name` to a unique string (e.g. "indeed", "linkedin").
    2. Implement `search()` returning a list of job dicts.

    Each returned job dict must contain at minimum:
    {
        "source":      str,   # matches source_name
        "external_id": str,   # unique ID within this source
        "title":       str,
        "company":     str,
        "location":    str,
        "url":         str,
        "description": str,
    }
    """

    source_name: str = "generic"

    def __init__(self):
        self._request_timestamps: List[float] = []
        self._cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._cache_ttl: float = settings.scrapers.cache_ttl_hours * 3600
        self._request_delay: float = settings.scrapers.request_delay_seconds

    # ══════════════════════════════════════════════════════════════
    #  ABSTRACT METHOD — must be implemented by every scraper
    # ══════════════════════════════════════════════════════════════
    @abc.abstractmethod
    async def search(
        self,
        keywords: List[str],
        location: str = "",
        max_results: int = 25,
    ) -> List[Dict[str, Any]]:
        """
        Search for jobs matching the given keywords and location.

        Args:
            keywords:    List of search terms, e.g. ["Python", "Developer"]
            location:    Geographic filter, e.g. "New York" or "Remote"
            max_results: Maximum number of results to return

        Returns:
            List of job dicts with the required fields listed above.
        """
        ...

    # ══════════════════════════════════════════════════════════════
    #  ID GENERATION
    # ══════════════════════════════════════════════════════════════
    @staticmethod
    def make_id(*parts: str) -> str:
        """
        Generate a deterministic, collision-resistant external_id
        from arbitrary input strings.

        Uses SHA-256 hashing truncated to 16 hex characters (64 bits).
        This gives ~1 in 18 quintillion chance of collision per pair,
        which is safe for job-listing volumes.

        Examples:
            make_id("Senior Python Dev", "TechCorp", "New York")
            # -> "a3f7c9e2b1d04856"

            make_id("Data Engineer", "DataCo", "Remote")
            # -> "7e2f1a9b3c5d6e80"

        Args:
            *parts: Any number of strings to combine into the hash input.
                    Typical usage: (title, company, location)

        Returns:
            16-character hex string.
        """
        # Join with pipe delimiter to avoid collisions between
        # ("AB", "CD") and ("A", "BCD")
        raw = "|".join(str(p).strip().lower() for p in parts)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    # ══════════════════════════════════════════════════════════════
    #  RATE LIMITING
    # ══════════════════════════════════════════════════════════════
    async def _enforce_rate_limit(self) -> None:
        """
        Enforce minimum delay between HTTP requests to avoid
        overwhelming APIs or triggering rate limits.

        Uses the `scrapers.request_delay_seconds` config value.
        """
        now = time.monotonic()

        # Clean old timestamps (older than 60 seconds)
        self._request_timestamps = [
            t for t in self._request_timestamps if now - t < 60
        ]

        if self._request_timestamps:
            elapsed = now - self._request_timestamps[-1]
            if elapsed < self._request_delay:
                wait = self._request_delay - elapsed
                log.debug(
                    "%s: rate limiting, waiting %.2fs",
                    self.source_name, wait,
                )
                await asyncio.sleep(wait)

        self._request_timestamps.append(time.monotonic())

    # ══════════════════════════════════════════════════════════════
    #  RESULT CACHING
    # ══════════════════════════════════════════════════════════════
    def _cache_key(self, keywords: List[str], location: str) -> str:
        """Build a deterministic cache key from search parameters."""
        parts = sorted(k.lower().strip() for k in keywords)
        return f"{self.source_name}|{'_'.join(parts)}|{location.lower().strip()}"

    def _get_cached(
        self, keywords: List[str], location: str
    ) -> Optional[List[Dict[str, Any]]]:
        """Return cached results if still valid, otherwise None."""
        key = self._cache_key(keywords, location)
        if key in self._cache:
            cached_time, cached_results = self._cache[key]
            age = time.time() - cached_time
            if age < self._cache_ttl:
                log.info(
                    "%s: returning %d cached results (age=%.0fs)",
                    self.source_name, len(cached_results), age,
                )
                return cached_results
            else:
                del self._cache[key]
                log.debug("%s: cache expired for key %s", self.source_name, key)
        return None

    def _set_cached(
        self, keywords: List[str], location: str, results: List[Dict[str, Any]]
    ) -> None:
        """Store results in the in-memory cache."""
        key = self._cache_key(keywords, location)
        self._cache[key] = (time.time(), results)
        log.debug(
            "%s: cached %d results under key %s",
            self.source_name, len(results), key,
        )

    def clear_cache(self) -> None:
        """Remove all cached results for this scraper."""
        count = len(self._cache)
        self._cache.clear()
        log.info("%s: cleared %d cache entries", self.source_name, count)

    # ══════════════════════════════════════════════════════════════
    #  RETRY LOGIC
    # ══════════════════════════════════════════════════════════════
    async def search_with_retry(
        self,
        keywords: List[str],
        location: str = "",
        max_results: int = 25,
        max_retries: int = 3,
        backoff_factor: float = 2.0,
    ) -> List[Dict[str, Any]]:
        """
        Wrapper around search() that adds:
        - In-memory caching
        - Automatic retries with exponential backoff
        - Rate limiting between attempts

        Use this instead of search() directly when you want resilience.
        """
        # Check cache first
        cached = self._get_cached(keywords, location)
        if cached is not None:
            return cached

        last_error: Optional[Exception] = None

        for attempt in range(1, max_retries + 1):
            try:
                await self._enforce_rate_limit()
                results = await self.search(keywords, location, max_results)

                # Validate and normalize results
                validated = self._validate_results(results)

                # Cache successful results
                if validated:
                    self._set_cached(keywords, location, validated)

                log.info(
                    "%s: search succeeded on attempt %d, %d results",
                    self.source_name, attempt, len(validated),
                )
                return validated

            except RateLimitError as exc:
                wait = backoff_factor ** attempt * 5  # longer wait for rate limits
                log.warning(
                    "%s: rate limited on attempt %d, waiting %.1fs: %s",
                    self.source_name, attempt, wait, exc,
                )
                last_error = exc
                await asyncio.sleep(wait)

            except AuthenticationError as exc:
                # Don't retry auth errors
                log.error("%s: authentication failed: %s", self.source_name, exc)
                raise

            except Exception as exc:
                wait = backoff_factor ** attempt
                log.warning(
                    "%s: attempt %d failed, waiting %.1fs: %s",
                    self.source_name, attempt, wait, exc,
                )
                last_error = exc
                if attempt < max_retries:
                    await asyncio.sleep(wait)

        log.error(
            "%s: all %d attempts failed, last error: %s",
            self.source_name, max_retries, last_error,
        )
        return []

    # ══════════════════════════════════════════════════════════════
    #  RESULT VALIDATION & NORMALIZATION
    # ══════════════════════════════════════════════════════════════
    _REQUIRED_FIELDS = {"source", "external_id", "title", "company", "location", "url", "description"}

    def _validate_results(
        self, results: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """
        Validate and normalize a list of job dicts.
        - Ensures all required fields exist.
        - Strips whitespace from string fields.
        - Removes duplicates by external_id.
        - Logs warnings for invalid entries.
        """
        validated: List[Dict[str, Any]] = []
        seen_ids: set = set()

        for i, job in enumerate(results):
            # Check required fields
            missing = self._REQUIRED_FIELDS - set(job.keys())
            if missing:
                log.warning(
                    "%s: job at index %d missing fields %s, filling defaults",
                    self.source_name, i, missing,
                )
                for field in missing:
                    job[field] = ""

            # Ensure source matches this scraper
            job["source"] = self.source_name

            # Generate external_id if empty
            if not job.get("external_id"):
                job["external_id"] = self.make_id(
                    job.get("title", ""),
                    job.get("company", ""),
                    job.get("location", ""),
                )

            # Deduplicate
            eid = job["external_id"]
            if eid in seen_ids:
                log.debug("%s: skipping duplicate external_id=%s", self.source_name, eid)
                continue
            seen_ids.add(eid)

            # Strip whitespace from all string fields
            for key, value in job.items():
                if isinstance(value, str):
                    job[key] = value.strip()

            # Skip jobs with no title
            if not job.get("title"):
                log.debug("%s: skipping job with empty title at index %d", self.source_name, i)
                continue

            validated.append(job)

        return validated

    # ══════════════════════════════════════════════════════════════
    #  DESCRIPTION CLEANING
    # ══════════════════════════════════════════════════════════════
    @staticmethod
    def clean_description(html_or_text: str, max_length: int = 3000) -> str:
        """
        Clean a job description that may contain HTML tags.
        Strips tags, normalizes whitespace, and truncates.

        Args:
            html_or_text: Raw description text, possibly with HTML.
            max_length:   Maximum character length for the output.

        Returns:
            Cleaned plain-text description.
        """
        import re

        if not html_or_text:
            return ""

        text = html_or_text

        # Remove HTML tags
        text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
        text = re.sub(r"<li\s*>", "\n• ", text, flags=re.IGNORECASE)
        text = re.sub(r"<p\s*>", "\n", text, flags=re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", text)

        # Decode common HTML entities
        text = text.replace("&amp;", "&")
        text = text.replace("&lt;", "<")
        text = text.replace("&gt;", ">")
        text = text.replace("&quot;", '"')
        text = text.replace("&#39;", "'")
        text = text.replace("&nbsp;", " ")

        # Normalize whitespace
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = text.strip()

        # Truncate
        if len(text) > max_length:
            text = text[:max_length] + "..."

        return text

    # ══════════════════════════════════════════════════════════════
    #  STRING REPRESENTATION
    # ══════════════════════════════════════════════════════════════
    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} source='{self.source_name}'>"
