"""
linkedin_official.py
LinkedIn job scraper using the official LinkedIn API (Marketing Developer Platform).

Prerequisites:
1. Create a LinkedIn Developer App at https://www.linkedin.com/developers/
2. Request access to the Jobs Posting API or Marketing Developer Platform.
3. Generate OAuth2 client credentials (client_id and client_secret).
4. Set LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET in .env

IMPORTANT: The LinkedIn Jobs API is restricted to approved partners.
Most developers will need to apply for access. This implementation
handles the full OAuth2 client_credentials flow and job search.
If your app is not approved for job search, use linkedin_rapidapi.py instead.
"""

import asyncio
import time
from typing import Any, Dict, List, Optional

import httpx

from scrapers.base import BaseScraper
from utils.config_loader import settings
from utils.logger import get_logger

log = get_logger(__name__)


class _TokenCache:
    """Simple in-memory cache for the OAuth2 access token."""

    def __init__(self):
        self.access_token: Optional[str] = None
        self.expires_at: float = 0.0

    @property
    def is_valid(self) -> bool:
        return (
            self.access_token is not None
            and time.time() < self.expires_at - 60  # refresh 60s early
        )


_token_cache = _TokenCache()


class LinkedInOfficialScraper(BaseScraper):
    source_name = "linkedin"

    TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"

    # LinkedIn API v2 endpoints
    # The exact endpoint depends on your approved API product.
    # "jobSearch" is part of the Marketing/Talent Solutions API.
    JOBS_SEARCH_URL = "https://api.linkedin.com/v2/jobSearch"
    JOBS_DETAIL_URL = "https://api.linkedin.com/v2/jobs"

    # ── OAuth2 client_credentials flow ────────────────────────────
    async def _get_access_token(self) -> str:
        """Obtain or return cached OAuth2 access token."""
        if _token_cache.is_valid:
            return _token_cache.access_token

        client_id = settings.linkedin_client_id
        client_secret = settings.linkedin_client_secret

        if not client_id or not client_secret:
            raise RuntimeError(
                "LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET must be set in .env"
            )

        log.info("LinkedInOfficial: requesting new OAuth2 token")

        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                self.TOKEN_URL,
                data={
                    "grant_type": "client_credentials",
                    "client_id": client_id,
                    "client_secret": client_secret,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            resp.raise_for_status()
            data = resp.json()

        _token_cache.access_token = data["access_token"]
        _token_cache.expires_at = time.time() + data.get("expires_in", 3600)

        log.info("LinkedInOfficial: token acquired, expires in %ds", data.get("expires_in", 3600))
        return _token_cache.access_token

    def _auth_headers(self, token: str) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-Restli-Protocol-Version": "2.0.0",
            "LinkedIn-Version": "202401",
        }

    # ── Job search ────────────────────────────────────────────────
    async def search(
        self,
        keywords: List[str],
        location: str = "",
        max_results: int = 25,
    ) -> List[Dict[str, Any]]:
        log.info(
            "LinkedInOfficial: searching for '%s' in '%s'",
            " ".join(keywords),
            location,
        )

        jobs: List[Dict[str, Any]] = []

        try:
            token = await self._get_access_token()
        except Exception as exc:
            log.error("LinkedInOfficial: failed to get access token: %s", exc)
            return jobs

        # Build the search query
        # The LinkedIn API uses a specific query format.
        # This varies by API product — adjust to your approved endpoints.
        query = " ".join(keywords)
        params: Dict[str, Any] = {
            "keywords": query,
            "count": min(max_results, 50),  # LinkedIn API max per page
            "start": 0,
        }

        # Add location filter if provided
        # LinkedIn uses geoUrn for location. For simplicity we pass as keyword.
        if location:
            params["locationFallback"] = location

        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(
                    self.JOBS_SEARCH_URL,
                    headers=self._auth_headers(token),
                    params=params,
                )

                if resp.status_code == 403:
                    log.error(
                        "LinkedInOfficial: 403 Forbidden. Your app may not have "
                        "access to the Jobs Search API. Apply at "
                        "https://www.linkedin.com/developers/ for access."
                    )
                    return jobs

                resp.raise_for_status()
                data = resp.json()

            # Parse the response
            # LinkedIn v2 API returns results in "elements" array
            elements = data.get("elements", [])
            log.info("LinkedInOfficial: received %d elements", len(elements))

            # Collect job URNs for detail fetching
            job_urns = []
            for element in elements[:max_results]:
                # The search response contains job URNs like "urn:li:job:123456"
                job_urn = (
                    element.get("jobPosting")
                    or element.get("entityUrn")
                    or element.get("*jobPosting")
                    or ""
                )
                if job_urn:
                    job_urns.append(job_urn)

            # Fetch full details for each job
            if job_urns:
                jobs = await self._fetch_job_details(token, job_urns, location)
            else:
                # Try to parse inline data if available
                for element in elements[:max_results]:
                    title = (
                        element.get("title", {}).get("text", "")
                        or element.get("title", "Unknown Title")
                    )
                    company_info = element.get("companyDetails", {})
                    company = (
                        company_info.get("company", {}).get("name", "")
                        or element.get("companyName", "Unknown Company")
                    )
                    loc = element.get("formattedLocation", location)
                    description = element.get("description", {}).get("text", "")

                    job_id = element.get("jobPostingId", "")
                    if not job_id:
                        urn = element.get("entityUrn", "")
                        job_id = urn.split(":")[-1] if urn else self.make_id(title, company, loc)

                    job_url = f"https://www.linkedin.com/jobs/view/{job_id}"

                    jobs.append({
                        "source": self.source_name,
                        "external_id": str(job_id),
                        "title": title if isinstance(title, str) else str(title),
                        "company": company if isinstance(company, str) else str(company),
                        "location": loc,
                        "url": job_url,
                        "description": description if isinstance(description, str) else str(description),
                    })

            log.info("LinkedInOfficial: parsed %d jobs total", len(jobs))

        except httpx.HTTPStatusError as exc:
            log.error(
                "LinkedInOfficial HTTP error %s: %s",
                exc.response.status_code,
                exc.response.text[:500],
            )
        except Exception as exc:
            log.error("LinkedInOfficial failed: %s", exc)

        return jobs

    # ── Fetch individual job details ──────────────────────────────
    async def _fetch_job_details(
        self,
        token: str,
        job_urns: List[str],
        fallback_location: str = "",
    ) -> List[Dict[str, Any]]:
        """Fetch full job details for a list of LinkedIn job URNs.

        LinkedIn v2 API supports batch fetching via decoration or
        individual GET requests. We try batch first, fall back to
        individual requests with concurrency limiting.
        """
        jobs: List[Dict[str, Any]] = []

        # Extract numeric IDs from URNs like "urn:li:job:123456"
        job_ids = []
        for urn in job_urns:
            if ":" in urn:
                numeric_id = urn.split(":")[-1]
            else:
                numeric_id = urn
            job_ids.append(numeric_id)

        # ── Attempt batch fetch ──────────────────────────────────
        try:
            batch_jobs = await self._batch_fetch(token, job_ids, fallback_location)
            if batch_jobs:
                return batch_jobs
            log.info("LinkedInOfficial: batch fetch returned empty, trying individual")
        except Exception as exc:
            log.warning("LinkedInOfficial: batch fetch failed (%s), trying individual", exc)

        # ── Fall back to individual requests with concurrency limit ──
        semaphore = asyncio.Semaphore(5)  # max 5 concurrent requests

        async def fetch_one(jid: str) -> Optional[Dict[str, Any]]:
            async with semaphore:
                try:
                    return await self._fetch_single_job(token, jid, fallback_location)
                except Exception as exc:
                    log.warning("LinkedInOfficial: failed to fetch job %s: %s", jid, exc)
                    return None

        tasks = [fetch_one(jid) for jid in job_ids]
        results = await asyncio.gather(*tasks)

        for result in results:
            if result is not None:
                jobs.append(result)

        log.info("LinkedInOfficial: fetched %d/%d job details individually", len(jobs), len(job_ids))
        return jobs

    async def _batch_fetch(
        self,
        token: str,
        job_ids: List[str],
        fallback_location: str,
    ) -> List[Dict[str, Any]]:
        """Try LinkedIn's batch decoration endpoint for multiple jobs at once."""
        # LinkedIn v2 batch format: GET /jobs?ids=List(id1,id2,...)
        ids_param = ",".join(job_ids[:50])  # API limit
        url = f"{self.JOBS_DETAIL_URL}?ids=List({ids_param})"

        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                url,
                headers=self._auth_headers(token),
            )
            resp.raise_for_status()
            data = resp.json()

        results_map = data.get("results", {})
        statuses = data.get("statuses", {})
        errors = data.get("errors", {})

        jobs: List[Dict[str, Any]] = []

        for jid in job_ids:
            status = statuses.get(jid, 404)
            if status != 200:
                err_msg = errors.get(jid, {}).get("message", "Unknown error")
                log.warning("LinkedInOfficial: batch job %s status=%s error=%s", jid, status, err_msg)
                continue

            item = results_map.get(jid, {})
            parsed = self._parse_job_detail(item, jid, fallback_location)
            if parsed:
                jobs.append(parsed)

        return jobs

    async def _fetch_single_job(
        self,
        token: str,
        job_id: str,
        fallback_location: str,
    ) -> Optional[Dict[str, Any]]:
        """Fetch a single job's full details by numeric ID."""
        url = f"{self.JOBS_DETAIL_URL}/{job_id}"

        # Add field projections to get all relevant data
        params = {
            "projection": "(id,title,description,companyDetails,locationDescription,"
                          "formattedLocation,listedAt,expireAt,workplaceType,"
                          "seniorityLevel,employmentStatus,industries,jobFunctions,"
                          "applyMethod)"
        }

        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                url,
                headers=self._auth_headers(token),
                params=params,
            )
            # Don't raise on 404 — just return None
            if resp.status_code == 404:
                log.info("LinkedInOfficial: job %s not found (404)", job_id)
                return None
            resp.raise_for_status()
            item = resp.json()

        return self._parse_job_detail(item, job_id, fallback_location)

    def _parse_job_detail(
        self,
        item: Dict[str, Any],
        job_id: str,
        fallback_location: str,
    ) -> Optional[Dict[str, Any]]:
        """Parse a single LinkedIn API job detail response into our standard format."""
        if not item:
            return None

        # ── Title ─────────────────────────────────────────────────
        title_field = item.get("title", "")
        if isinstance(title_field, dict):
            title = title_field.get("text", "") or title_field.get("localized", {}).get("en_US", "")
        else:
            title = str(title_field) if title_field else "Unknown Title"

        # ── Company ───────────────────────────────────────────────
        company_details = item.get("companyDetails", {})
        if isinstance(company_details, dict):
            company_obj = company_details.get("company", {})
            if isinstance(company_obj, dict):
                company = company_obj.get("name", "Unknown Company")
            else:
                company = str(company_obj) if company_obj else "Unknown Company"
        else:
            company = "Unknown Company"

        # Also check alternative field names
        if company == "Unknown Company":
            company = item.get("companyName", "") or item.get("employer", "") or "Unknown Company"

        # ── Location ──────────────────────────────────────────────
        location = (
            item.get("formattedLocation", "")
            or item.get("locationDescription", "")
            or fallback_location
        )
        if isinstance(location, dict):
            location = location.get("text", "") or location.get("localized", {}).get("en_US", "")

        # Remote status
        workplace_type = item.get("workplaceType", "")
        if workplace_type and "REMOTE" in str(workplace_type).upper():
            location = f"Remote — {location}" if location else "Remote"

        # ── Description ───────────────────────────────────────────
        desc_field = item.get("description", "")
        if isinstance(desc_field, dict):
            description = desc_field.get("text", "") or desc_field.get("localized", {}).get("en_US", "")
        else:
            description = str(desc_field) if desc_field else ""

        if len(description) > 3000:
            description = description[:3000] + "..."

        # ── Enrich description with metadata ──────────────────────
        meta_lines = []

        # Seniority level
        seniority = item.get("seniorityLevel", "")
        if seniority:
            meta_lines.append(f"Seniority: {seniority}")

        # Employment type
        employment_status = item.get("employmentStatus", "")
        if employment_status:
            meta_lines.append(f"Employment: {employment_status}")

        # Industries
        industries = item.get("industries", [])
        if industries:
            if isinstance(industries[0], dict):
                ind_names = [i.get("name", "") for i in industries if i.get("name")]
            else:
                ind_names = [str(i) for i in industries]
            if ind_names:
                meta_lines.append(f"Industries: {', '.join(ind_names[:5])}")

        # Job functions
        job_functions = item.get("jobFunctions", [])
        if job_functions:
            if isinstance(job_functions[0], dict):
                func_names = [f.get("name", "") for f in job_functions if f.get("name")]
            else:
                func_names = [str(f) for f in job_functions]
            if func_names:
                meta_lines.append(f"Functions: {', '.join(func_names[:5])}")

        # Posted date
        listed_at = item.get("listedAt")
        if listed_at:
            # LinkedIn returns epoch milliseconds
            if isinstance(listed_at, (int, float)):
                from datetime import datetime, timezone
                posted_dt = datetime.fromtimestamp(listed_at / 1000, tz=timezone.utc)
                meta_lines.append(f"Posted: {posted_dt.strftime('%Y-%m-%d')}")
            else:
                meta_lines.append(f"Posted: {listed_at}")

        # Expiry date
        expire_at = item.get("expireAt")
        if expire_at:
            if isinstance(expire_at, (int, float)):
                from datetime import datetime, timezone
                expire_dt = datetime.fromtimestamp(expire_at / 1000, tz=timezone.utc)
                meta_lines.append(f"Expires: {expire_dt.strftime('%Y-%m-%d')}")

        # Apply method
        apply_method = item.get("applyMethod", {})
        if isinstance(apply_method, dict):
            apply_url = apply_method.get("companyApplyUrl", "") or apply_method.get("easyApplyUrl", "")
        else:
            apply_url = ""

        if meta_lines:
            description = " | ".join(meta_lines) + "\n\n" + description

        # ── URL ───────────────────────────────────────────────────
        job_url = apply_url or f"https://www.linkedin.com/jobs/view/{job_id}"

        # ── Build final job dict ──────────────────────────────────
        return {
            "source": self.source_name,
            "external_id": str(job_id),
            "title": title,
            "company": company,
            "location": location,
            "url": job_url,
            "description": description,
        }
