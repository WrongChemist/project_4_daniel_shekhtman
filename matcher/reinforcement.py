"""
reinforcement.py
Adjusts match thresholds based on user feedback (thumbs up/down).
Simple reinforcement-style logic: positive feedback lowers threshold slightly
(show more like this), negative feedback raises it (be stricter).
"""

from typing import List, Dict, Any

from utils.config_loader import settings
from utils.db import (
    get_feedback_for_user,
    get_reinforcement_threshold,
    set_reinforcement_threshold,
)
from utils.logger import get_logger

log = get_logger(__name__)


def update_threshold_from_feedback(user_id: int) -> float:
    """Recalculate the user's adjusted threshold from recent feedback.

    Logic:
    - Start from the base similarity_threshold in config.
    - For each positive rating on a job whose score was below threshold -> lower threshold.
    - For each negative rating on a job whose score was above threshold -> raise threshold.
    - Changes are scaled by learning_rate.
    - Threshold is clamped to [min_threshold, max_threshold].

    Returns the new threshold value.
    """
    cfg = settings.reinforcement
    if not cfg.enabled:
        return settings.matching.similarity_threshold

    base = settings.matching.similarity_threshold
    lr = cfg.learning_rate
    min_t = cfg.min_threshold
    max_t = cfg.max_threshold
    window = cfg.feedback_window_days

    current = get_reinforcement_threshold(user_id)
    if current is None:
        current = base

    feedback_rows = get_feedback_for_user(user_id, days=window)
    if not feedback_rows:
        log.info("No feedback for user %s, keeping threshold %.4f", user_id, current)
        return current

    adjustment = 0.0
    for fb in feedback_rows:
        rating = fb["rating"]          # +1 or -1
        job_score = fb["match_score"]   # the job's match_score

        if rating > 0 and job_score < current:
            # User liked a job we almost filtered out -> loosen threshold
            adjustment -= lr
        elif rating < 0 and job_score >= current:
            # User disliked a highly-scored job -> tighten threshold
            adjustment += lr
        elif rating > 0 and job_score >= current:
            # Positive confirmation, small loosening
            adjustment -= lr * 0.25
        elif rating < 0 and job_score < current:
            # Already below threshold, small tightening
            adjustment += lr * 0.25

    new_threshold = max(min_t, min(max_t, current + adjustment))
    set_reinforcement_threshold(user_id, new_threshold)

    log.info(
        "Reinforcement update for user %s: %.4f -> %.4f (adjustment=%.4f, feedbacks=%d)",
        user_id, current, new_threshold, adjustment, len(feedback_rows),
    )
    return new_threshold
