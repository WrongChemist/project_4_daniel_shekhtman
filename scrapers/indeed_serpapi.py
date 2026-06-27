"""
indeed_serpapi.py
Indeed job scraper using SerpAPI.
Docs: https://serpapi.com/indeed-jobs-api

Requires SERPAPI_KEY in .env
"""

import asyncio
from typing import Any, Dict, List

import httpx

from scrapers.base import BaseScraper
from utils.config_loader import settings
from utils.logger import get_logger

log = get_logger(__name__)


class IndeedSerpAPIScraper(BaseScraper):
    source_name = "indeed"

    async def search(
        self,
        keywords: List[str],
        location: str = "",
        max_results: int = 25,
    ) -> List[Dict[str, Any]]:
        query = " ".join(keywords)
        base_url = settings.scrapers.serpapi.base_url

        params = {
            "engine": "indeed",
            "q": query,
            "l": location,
            "api_key": settings.serpapi_key,
            "num": str(max_results),
            "start": "0",
        }

        log.info("IndeedSerpAPI: searching for '%s' in '%s'", query, location)

        jobs: List[Dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(base_url, params=params)
                resp.raise_for_status()
                data = resp.json()

            raw_jobs = data.get("jobs_results", [])
            log.info("IndeedSerpAPI: received %d raw results", len(raw_jobs))

            for item in raw_jobs[:max_results]:
                title = item.get("title", "Unknown Title")
                company = item.get("company_name", "Unknown Company")
                loc = item.get("location", "")
                description = item.get("description", "")
                job_url = item.get("link", "")
                detected_extensions = item.get("detected_extensions", {})

                # Enrich description with metadata
                salary = detected_extensions.get("salary", "")
                schedule = detected_extensions.get("schedule_type", "")
                posted = detected_extensions.get("posted_at", "")

                meta_parts = []
                if salary:
                    meta_parts.append(f"Salary: {salary}")
                if schedule:
                    meta_parts.append(f"Type: {schedule}")
                if posted:
                    meta_parts.append(f"Posted: {posted}")

                if meta_parts:
                    description = " | ".join(meta_parts) + "\n\n" + description

                external_id = item.get("job_id", self.make_id(title, company, loc))

                jobs.append({
                    "source": self.source_name,
                    "external_id": external_id,
                    "title": title,
                    "company": company,
                    "location": loc,
                    "url": job_url,
                    "description": description,
                })

            log.info("IndeedSerpAPI: parsed %d jobs", len(jobs))

        except httpx.HTTPStatusError as exc:
            log.error(
                "IndeedSerpAPI HTTP error %s: %s",
                exc.response.status_code,
                exc.response.text[:500],
            )
        except Exception as exc:
            log.error("IndeedSerpAPI failed: %s", exc)

        return jobs
