"""
cv_parser.py
Parses CV text using OpenAI structured extraction, with a rule-based fallback.
"""

import json
import re
from typing import Any, Dict, List, Optional

from openai import OpenAI, APIError
from utils.config_loader import settings
from utils.logger import get_logger

log = get_logger(__name__)

# ── OpenAI client (lazy) ──────────────────────────────────────────────
_client: Optional[OpenAI] = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=settings.openai_api_key)
    return _client


# ── Structured prompt for CV extraction ───────────────────────────────
_EXTRACTION_PROMPT = """You are an expert CV parser. Given the raw text of a CV / résumé,
extract structured information and return **only** valid JSON with these keys:

{
  "name": "string or null",
  "email": "string or null",
  "phone": "string or null",
  "summary": "brief professional summary string",
  "skills": ["list", "of", "skills"],
  "experience": [
    {
      "title": "Job Title",
      "company": "Company Name",
      "duration": "e.g. Jan 2020 - Dec 2022",
      "description": "short description"
    }
  ],
  "education": [
    {
      "degree": "Degree name",
      "institution": "University / School",
      "year": "graduation year or range"
    }
  ],
  "certifications": ["list of certifications"],
  "languages": ["list of spoken languages"],
  "desired_roles": ["roles the candidate seems suited for"],
  "keywords": ["important domain keywords extracted from the CV"]
}

Return ONLY the JSON. No markdown fences, no explanation.
"""


def parse_cv_openai(raw_text: str) -> Dict[str, Any]:
    """Use OpenAI chat completion to extract structured CV data."""
    log.info("Parsing CV via OpenAI (%s)", settings.openai_cfg.chat_model)
    try:
        client = _get_client()
        response = client.chat.completions.create(
            model=settings.openai_cfg.chat_model,
            temperature=settings.openai_cfg.temperature,
            max_tokens=settings.openai_cfg.max_tokens,
            messages=[
                {"role": "system", "content": _EXTRACTION_PROMPT},
                {"role": "user", "content": raw_text[:12000]},  # cap input length
            ],
        )
        content = response.choices[0].message.content.strip()
        # Strip markdown fences if present
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*", "", content)
            content = re.sub(r"\s*```$", "", content)
        parsed = json.loads(content)
        log.info("OpenAI CV parse succeeded")
        return parsed
    except (APIError, json.JSONDecodeError, Exception) as exc:
        log.warning("OpenAI CV parse failed (%s), falling back to rule-based", exc)
        return parse_cv_fallback(raw_text)


def parse_cv_fallback(raw_text: str) -> Dict[str, Any]:
    """Rule-based fallback parser using regex heuristics."""
    log.info("Running rule-based CV parser")

    text = raw_text or ""

    # Email
    email_match = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
    email = email_match.group(0) if email_match else None

    # Phone
    phone_match = re.search(
        r"(\+?\d{1,3}[\s\-]?)?\(?\d{2,4}\)?[\s\-]?\d{3,4}[\s\-]?\d{3,4}", text
    )
    phone = phone_match.group(0).strip() if phone_match else None

    # Name heuristic: first non-empty line
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    name = lines[0] if lines else None

    # Skills – look for a "Skills" section
    skills: List[str] = []
    skills_match = re.search(
        r"(?:skills|technical skills|core competencies)[:\s]*(.+?)(?:\n\n|\n[A-Z])",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if skills_match:
        raw_skills = skills_match.group(1)
        skills = [
            s.strip(" •·-–—,")
            for s in re.split(r"[,\n;|•·]", raw_skills)
            if s.strip(" •·-–—,")
        ]

    # Keywords – top meaningful words
    stop = {
        "the", "and", "a", "an", "in", "of", "to", "for", "with", "on",
        "at", "is", "was", "are", "were", "be", "been", "has", "have",
        "had", "do", "does", "did", "will", "would", "could", "should",
        "may", "might", "shall", "can", "this", "that", "it", "its",
        "i", "my", "me", "we", "our", "you", "your", "he", "she",
        "his", "her", "they", "them", "their", "or", "but", "if",
        "from", "by", "as", "not", "no", "so", "up", "out", "about",
        "which", "when", "what", "where", "who", "how", "all", "each",
        "every", "both", "few", "more", "most", "other", "some", "such",
        "than", "too", "very", "just", "also", "into", "over", "after",
    }
    words = re.findall(r"\b[a-zA-Z]{3,}\b", text.lower())
    freq: Dict[str, int] = {}
    for w in words:
        if w not in stop:
            freq[w] = freq.get(w, 0) + 1
    keywords = sorted(freq, key=freq.get, reverse=True)[:20]

    # Education
    education: List[Dict[str, str]] = []
    edu_match = re.search(
        r"(?:education|academic)[:\s]*(.+?)(?:\n\n|\n[A-Z]|\Z)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if edu_match:
        edu_lines = [
            l.strip() for l in edu_match.group(1).splitlines() if l.strip()
        ]
        for line in edu_lines[:5]:
            education.append({"degree": line, "institution": "", "year": ""})

    # Experience – simple heuristic
    experience: List[Dict[str, str]] = []
    exp_match = re.search(
        r"(?:experience|employment|work history)[:\s]*(.+?)(?:\n\n[A-Z]|\Z)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if exp_match:
        exp_lines = [
            l.strip() for l in exp_match.group(1).splitlines() if l.strip()
        ]
        for line in exp_lines[:10]:
            experience.append(
                {"title": line, "company": "", "duration": "", "description": ""}
            )

    # Summary – first ~200 chars after name
    summary_text = " ".join(lines[1:5])[:300] if len(lines) > 1 else ""

    result = {
        "name": name,
        "email": email,
        "phone": phone,
        "summary": summary_text,
        "skills": skills,
        "experience": experience,
        "education": education,
        "certifications": [],
        "languages": [],
        "desired_roles": [],
        "keywords": keywords,
    }

    log.info("Rule-based CV parse completed, found %d skills, %d keywords",
             len(skills), len(keywords))
    return result


def parse_cv(raw_text: str) -> Dict[str, Any]:
    """Main entry point: try OpenAI, fall back to rules."""
    if settings.openai_api_key and settings.openai_api_key.startswith("sk-"):
        return parse_cv_openai(raw_text)
    log.warning("No valid OpenAI key configured – using fallback parser")
    return parse_cv_fallback(raw_text)


def get_embedding(text: str) -> List[float]:
    """Return an embedding vector for the given text.
    Falls back to a simple TF-based pseudo-embedding if no API key."""
    if settings.openai_api_key and settings.openai_api_key.startswith("sk-"):
        try:
            client = _get_client()
            resp = client.embeddings.create(
                model=settings.matching.embedding_model,
                input=text[:8000],
            )
            return resp.data[0].embedding
        except Exception as exc:
            log.warning("Embedding API failed (%s), using pseudo-embedding", exc)

    # Pseudo-embedding fallback: 128-dim bag-of-characters hash
    import hashlib
    import struct

    h = hashlib.sha512(text.encode("utf-8")).digest()
    # Extend to 128 floats by hashing chunks
    vec: List[float] = []
    for i in range(128):
        chunk = hashlib.md5(f"{text[:200]}_{i}".encode()).digest()
        val = struct.unpack("f", chunk[:4])[0]
        # Normalise to [-1, 1]
        val = max(-1.0, min(1.0, val / 1e10))
        vec.append(val)
    return vec
