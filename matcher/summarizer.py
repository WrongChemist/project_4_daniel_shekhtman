"""
summarizer.py
Generates AI-written summaries for job matches.
Falls back to a simple extractive summary when OpenAI is unavailable.
"""

import json
import re
from typing import Any, Dict, Optional

from openai import OpenAI, APIError
from utils.config_loader import settings
from utils.logger import get_logger

log = get_logger(__name__)

_client: Optional[OpenAI] = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=settings.openai_api_key)
    return _client


_SUMMARY_PROMPT = """You are a career advisor. Given a job listing and a candidate profile summary,
write a concise 2-3 sentence summary explaining:
1. What the job is about.
2. Why it may be a good match (or stretch) for this candidate.

Be specific and professional. Output only the summary text, no labels or markdown."""


def summarize_job_match(
    job_title: str,
    job_description: str,
    cv_summary: str,
    category: str,
) -> str:
    """Generate an AI summary of why this job matches the candidate."""
    if settings.openai_api_key and settings.openai_api_key.startswith("sk-"):
        try:
            client = _get_client()
            user_msg = (
                f"Job Title: {job_title}\n"
                f"Job Description: {job_description[:1500]}\n"
                f"Candidate Summary: {cv_summary[:500]}\n"
                f"Match Category: {category}"
            )
            resp = client.chat.completions.create(
                model=settings.openai_cfg.chat_model,
                temperature=0.4,
                max_tokens=300,
                messages=[
                    {"role": "system", "content": _SUMMARY_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
            )
            summary = resp.choices[0].message.content.strip()
            log.info("AI summary generated for job: %s", job_title[:50])
            return summary
        except Exception as exc:
            log.warning("AI summary failed (%s), using fallback", exc)

    return _fallback_summary(job_title, job_description, category)


def _fallback_summary(title: str, description: str, category: str) -> str:
    """Simple extractive fallback summary."""
    desc_clean = re.sub(r"\s+", " ", description).strip()
    snippet = desc_clean[:200]
    if len(desc_clean) > 200:
        snippet += "..."

    cat_text = {
        "Fit": "This role closely matches your profile.",
        "Stretch": "This role is a stretch but could expand your skills.",
        "Creative": "This role is outside your core area but could offer a creative career pivot.",
    }.get(category, "Review this role for potential fit.")

    return f"{title}: {snippet} — {cat_text}"


def batch_summarize(
    jobs: list[Dict[str, Any]],
    cv_summary: str,
    max_ai_summaries: int = 10,
) -> list[Dict[str, Any]]:
    """Add summaries to a list of job dicts. Uses AI for top N, fallback for rest."""
    log.info("Generating summaries for %d jobs (AI limit=%d)", len(jobs), max_ai_summaries)

    for i, job in enumerate(jobs):
        title = job.get("title", "")
        desc = job.get("description", "")
        category = job.get("category", "Unknown")

        if i < max_ai_summaries:
            job["summary"] = summarize_job_match(title, desc, cv_summary, category)
        else:
            job["summary"] = _fallback_summary(title, desc, category)

    return jobs
