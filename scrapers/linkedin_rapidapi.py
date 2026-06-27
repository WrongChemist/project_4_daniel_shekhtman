"""
linkedin_rapidapi.py
LinkedIn job scraper using RapidAPI JSearch API.
JSearch indexes LinkedIn listings alongside Indeed.

Requires RAPIDAPI_KEY in .env
"""

import asyncio
from typing import Any, Dict, List

import httpx

from scrapers.base import BaseScraper
from utils.config_loader import settings
from utils.logger import get_logger

log = get_logger(__name__)


class LinkedInRapidAPIScraper(BaseScraper):
    source_name = "linkedin"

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

        # JSearch lets you filter by employer/site using query syntax
        # Adding "site:linkedin.com" biases results toward LinkedIn listings
        params = {
            "query": f"{query} site:linkedin.com",
            "page": "1",
            "num_pages": str(max(1, max_results // 10)),
            "date_posted": "month",
            "remote_jobs_only": "false",
            "employment_types": "FULLTIME,CONTRACTOR,PARTTIME",
        }

        log.info("LinkedInRapidAPI: searching for '%s'", query)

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
            log.info("LinkedInRapidAPI: received %d raw results", len(raw_jobs))

            for item in raw_jobs[:max_results]:
                title = item.get("job_title", "Unknown Title")
                company = item.get("employer_name", "Unknown Company")
                employer_logo = item.get("employer_logo", "")
                employer_website = item.get("employer_website", "")

                # Build location string
                city = item.get("job_city", "")
                state = item.get("job_state", "")
                country = item.get("job_country", "")
                location_str = ", ".join(p for p in [city, state, country] if p)
                if item.get("job_is_remote"):
                    location_str = f"Remote — {location_str}" if location_str else "Remote"

                description = item.get("job_description", "")
                if len(description) > 3000:
                    description = description[:3000] + "..."

                job_url = item.get("job_apply_link") or item.get("job_google_link", "")
                external_id = item.get("job_id", self.make_id(title, company, location_str))

                # Salary
                salary_min = item.get("job_min_salary")
                salary_max = item.get("job_max_salary")
                salary_period = item.get("job_salary_period", "")
                salary_currency = item.get("job_salary_currency", "USD")
                salary_str = ""
                if salary_min and salary_max:
                    salary_str = f"{salary_currency} {salary_min:,.0f}-{salary_max:,.0f} {salary_period}"
                elif salary_min:
                    salary_str = f"{salary_currency} {salary_min:,.0f}+ {salary_period}"

                if salary_str:
                    description = f"Salary: {salary_str}\n\n{description}"

                # Job type and posted date
                job_type = item.get("job_employment_type", "")
                posted_at = item.get("job_posted_at_datetime_utc", "")
                offer_expiration = item.get("job_offer_expiration_datetime_utc", "")

                meta_parts = []
                if job_type:
                    meta_parts.append(f"Type: {job_type}")
                if posted_at:
                    meta_parts.append(f"Posted: {posted_at[:10]}")
                if offer_expiration:
                    meta_parts.append(f"Expires: {offer_expiration[:10]}")
                if employer_website:
                    meta_parts.append(f"Company site: {employer_website}")

                if meta_parts:
                    description = " | ".join(meta_parts) + "\n\n" + description

                # Highlights (qualifications, responsibilities, benefits)
                highlights = item.get("job_highlights", {})
                qualifications = highlights.get("Qualifications", [])
                responsibilities = highlights.get("Responsibilities", [])
                benefits = highlights.get("Benefits", [])

                if qualifications:
                    description += "\n\nQualifications:\n• " + "\n• ".join(qualifications[:10])
                if responsibilities:
                    description += "\n\nResponsibilities:\n• " + "\n• ".join(responsibilities[:10])
                if benefits:
                    description += "\n\nBenefits:\n• " + "\n• ".join(benefits[:8])

                # Required experience and education
                req_exp = item.get("job_required_experience", {})
                req_edu = item.get("job_required_education", {})

                if req_exp:
                    exp_months = req_exp.get("required_experience_in_months")
                    exp_no_needed = req_exp.get("no_experience_required", False)
                    if exp_months:
                        years = exp_months / 12
                        description += f"\n\nExperience required: {years:.1f} years"
                    elif exp_no_needed:
                        description += "\n\nNo prior experience required"

                if req_edu:
                    edu_level = req_edu.get("postgraduate_degree") and "Postgraduate" or \
                                req_edu.get("professional_certification") and "Professional Certification" or \
                                req_edu.get("bachelors_degree") and "Bachelor's" or \
                                req_edu.get("associates_degree") and "Associate's" or \
                                req_edu.get("high_school") and "High School" or ""
                    if edu_level:
                        description += f"\nEducation required: {edu_level}"

                jobs.append({
                    "source": self.source_name,
                    "external_id": external_id,
                    "title": title,
                    "company": company,
                    "location": location_str,
                    "url": job_url,
                    "description": description,
                })

            log.info("LinkedInRapidAPI: parsed %d jobs", len(jobs))

        except httpx.HTTPStatusError as exc:
            log.error(
                "LinkedInRapidAPI HTTP error %s: %s",
                exc.response.status_code,
                exc.response.text[:500],
            )
        except Exception as exc:
            log.error("LinkedInRapidAPI failed: %s", exc)

        return jobs
