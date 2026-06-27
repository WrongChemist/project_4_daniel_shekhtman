"""
filters.py
Categorises matched jobs as Fit / Stretch / Creative based on score thresholds.
Applies user-specific reinforcement threshold adjustments.
"""

from typing import Any, Dict, List, Optional

from utils.config_loader import settings
from utils.db import get_reinforcement_threshold
from utils.logger import get_logger

log = get_logger(__name__)


def _get_thresholds(user_id: int) -> Dict[str, float]:
    """Return fit and stretch thresholds, adjusted by reinforcement if available."""
    base_fit = settings.matching.categories.fit_threshold
    base_stretch = settings.matching.categories.stretch_threshold

    adjusted = get_reinforcement_threshold(user_id)
    if adjusted is not None:
        delta = adjusted - settings.matching.similarity_threshold
        fit_t = max(0.0, min(1.0, base_fit + delta))
        stretch_t = max(0.0, min(1.0, base_stretch + delta))
        log.info("Using adjusted thresholds for user %s: fit=%.3f stretch=%.3f",
                 user_id, fit_t, stretch_t)
        return {"fit": fit_t, "stretch": stretch_t}

    return {"fit": base_fit, "stretch": base_stretch}


def categorize_job(match_score: float, thresholds: Dict[str, float]) -> str:
    """Return Fit / Stretch / Creative based on score and thresholds."""
    if match_score >= thresholds["fit"]:
        return "Fit"
    elif match_score >= thresholds["stretch"]:
        return "Stretch"
    else:
        return "Creative"


def categorize_jobs(
    jobs: List[Dict[str, Any]],
    user_id: int,
) -> List[Dict[str, Any]]:
    """Add a 'category' field to every job dict."""
    thresholds = _get_thresholds(user_id)
    for job in jobs:
        score = job.get("match_score", 0.0)
        job["category"] = categorize_job(score, thresholds)
    counts = {}
    for j in jobs:
        cat = j["category"]
        counts[cat] = counts.get(cat, 0) + 1
    log.info("Categorized %d jobs: %s", len(jobs), counts)
    return jobs


def filter_jobs_by_threshold(
    jobs: List[Dict[str, Any]],
    user_id: int,
    min_score: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Remove jobs below the effective similarity threshold."""
    if min_score is None:
        adjusted = get_reinforcement_threshold(user_id)
        min_score = adjusted if adjusted is not None else settings.matching.similarity_threshold

    before = len(jobs)
    filtered = [j for j in jobs if j.get("match_score", 0.0) >= min_score]
    log.info("Filtered jobs: %d -> %d (threshold=%.3f)", before, len(filtered), min_score)
    return filtered
