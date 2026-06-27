"""
similarity.py
Provides semantic (embedding cosine) and keyword-overlap scoring.
"""

import json
import math
import re
from typing import Any, Dict, List, Set

from utils.config_loader import settings
from utils.cv_parser import get_embedding
from utils.logger import get_logger

log = get_logger(__name__)


def cosine_similarity(a: List[float], b: List[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _tokenize(text: str) -> Set[str]:
    """Lowercase split into word tokens >= 3 chars."""
    return {w for w in re.findall(r"\b[a-z]{3,}\b", text.lower())}


def keyword_overlap_score(cv_keywords: List[str], job_text: str) -> float:
    """Fraction of CV keywords found in the job text."""
    if not cv_keywords:
        return 0.0
    job_tokens = _tokenize(job_text)
    cv_set = {k.lower() for k in cv_keywords}
    if not cv_set:
        return 0.0
    matches = cv_set & job_tokens
    return len(matches) / len(cv_set)


def compute_match_score(
    cv_embedding: List[float],
    cv_keywords: List[str],
    job_text: str,
    job_embedding: List[float] | None = None,
) -> Dict[str, float]:
    """Return semantic_score, keyword_score, and combined match_score."""
    if job_embedding is None:
        job_embedding = get_embedding(job_text)

    semantic = cosine_similarity(cv_embedding, job_embedding)
    semantic = max(0.0, (semantic + 1.0) / 2.0)

    kw_score = keyword_overlap_score(cv_keywords, job_text)

    sw = settings.matching.semantic_weight
    kw_w = settings.matching.keyword_weight
    combined = sw * semantic + kw_w * kw_score

    return {
        "semantic_score": round(semantic, 4),
        "keyword_score": round(kw_score, 4),
        "match_score": round(combined, 4),
    }


def batch_score_jobs(
    cv_embedding: List[float],
    cv_keywords: List[str],
    jobs: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Score a list of job dicts in place, adding score fields and embedding."""
    log.info("Batch scoring %d jobs", len(jobs))
    scored = []
    for job in jobs:
        description = job.get("description", "")
        title = job.get("title", "")
        full_text = f"{title} {description}"

        job_emb = get_embedding(full_text)
        scores = compute_match_score(cv_embedding, cv_keywords, full_text, job_emb)

        job.update(scores)
        job["embedding_json"] = json.dumps(job_emb)
        scored.append(job)

    scored.sort(key=lambda j: j["match_score"], reverse=True)
    log.info("Batch scoring complete. Top score=%.4f",
             scored[0]["match_score"] if scored else 0.0)
    return scored
