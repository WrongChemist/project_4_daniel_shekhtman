"""
indeed_rapidapi.py
Indeed job scraper using RapidAPI JSearch API.
Docs: https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch

Requires RAPIDAPI_KEY in .env
"""

import asyncio
from typing import Any, Dict, List
from urllib.parse import quote_plus

import httpx

from scrapers.base import BaseScraper
from utils.config_loader import settings
from utils.logger import get_logger

log = get_logger(__name__)


class IndeedRapidAPIScraper(BaseScraper):
    source_name = "indeed"

    def _get_headers(self) -> Dict[str, str]:
        return {
            "X-RapidAPI-Key": settings.rapidapi_key,
            "X-RapidAPI-Host": settings.scrapers.rapidapi.jsearch_host,
        }

    async def search(
        self,
        keywords: List[str],
        location: str = "",
        max_results: int = 25,
    ) -> List[Dict[str, Any]]:
        query = " ".join(keywords)
        if location:
            query += f" in {location}"

        base_url = settings.scrapers.rapidapi.jsearch_base_url
        url = f"{base_url}/search"

        params = {
            "query": query,
            "page": "1",
            "num_pages": str(max(1, max_results // 10)),
            "date_posted": "month",  # Options: all, today, 3days, week, month
            "remote_jobs_only": "false",
            "employment_types": "FULLTIME,CONTRACTOR",
        }

        log.info("IndeedRapidAPI: searching for '%s'", query)

        jobs: List[Dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(
                    url,
                    headers=self._get_headers(),
                    params=params,
                )
                resp.raise_for_status()
                data = resp.json()

            raw_jobs = data.get("data", [])
            log.info("IndeedRapidAPI: received %d raw results", len(raw_jobs))

            for item in raw_jobs[:max_results]:
                # Extract fields from JSearch response format
                title = item.get("job_title", "Unknown Title")
                company = item.get("employer_name", "Unknown Company")
                loc = item.get("job_city", "")
                state = item.get("job_state", "")
                country = item.get("job_country", "")
                location_str = ", ".join(
                    p for p in [loc, state, country] if p
                )
                if item.get("job_is_remote"):
                    location_str = f"Remote — {location_str}" if location_str else "Remote"

                description = item.get("job_description", "")
                # Truncate very long descriptions
                if len(description) > 3000:
                    description = description[:3000] + "..."

                job_url = item.get("job_apply_link") or item.get("job_google_link", "")
                external_id = item.get("job_id", self.make_id(title, company, location_str))

                # Extract salary info if available
                salary_min = item.get("job_min_salary")
                salary_max = item.get("job_max_salary")
                salary_period = item.get("job_salary_period", "")
                salary_str = ""
                if salary_min and salary_max:
                    salary_str = f"${salary_min:,.0f}-${salary_max:,.0f} {salary_period}"
                elif salary_min:
                    salary_str = f"${salary_min:,.0f}+ {salary_period}"

                if salary_str:
                    description = f"Salary: {salary_str}\n\n{description}"

                # Extract required skills/qualifications
                highlights = item.get("job_highlights", {})
                qualifications = highlights.get("Qualifications", [])
                responsibilities = highlights.get("Responsibilities", [])

                if qualifications:
                    description += "\n\nQualifications:\n• " + "\n• ".join(qualifications[:10])
                if responsibilities:
                    description += "\n\nResponsibilities:\n• " + "\n• ".join(responsibilities[:10])

                jobs.append({
                    "source": self.source_name,
                    "external_id": external_id,
                    "title": title,
                    "company": company,
                    "location": location_str,
                    "url": job_url,
                    "description": description,
                })

            log.info("IndeedRapidAPI: parsed %d jobs", len(jobs))

        except httpx.HTTPStatusError as exc:
            log.error(
                "IndeedRapidAPI HTTP error %s: %s",
                exc.response.status_code,
                exc.response.text[:500],
            )
        except Exception as exc:
            log.error("IndeedRapidAPI failed: %s", exc)

        return jobs
