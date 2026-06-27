"""
app.py
Main FastAPI application: routes, background workers, startup/shutdown.
Complete single-file with all routes, background search worker,
scoring/categorization pipeline, and API endpoints.

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/` | Root redirect |
| `GET` | `/login` | Login page |
| `POST` | `/login` | Process login |
| `GET` | `/register` | Registration page |
| `POST` | `/register` | Process registration |
| `GET` | `/logout` | Clear session |
| `GET` | `/dashboard` | Main dashboard |
| `POST` | `/upload-cv` | Upload and parse CV |
| `POST` | `/search-jobs` | Start background job search |
| `GET` | `/results` | View matched jobs |
| `POST` | `/api/feedback` | Submit thumbs up/down |
| `GET` | `/api/search-status` | Poll search progress |
| `GET` | `/api/job/{id}` | Single job detail |
| `GET` | `/api/profile` | Parsed CV data |
| `GET` | `/api/export` | Export jobs as JSON |
| `GET` | `/api/export-csv` | Export jobs as CSV |
| `POST` | `/api/clear-jobs` | Delete all results |
| `GET` | `/api/feedback-stats` | Feedback history |
| `POST` | `/api/rescore` | Re-categorize jobs |
| `GET` | `/health` | Health check |
"""

import sys
import io

# Fix Windows console Unicode support
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import (
    BackgroundTasks,
    FastAPI,
    File,
    Form,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from fastapi_csrf_protect import CsrfProtect
from pydantic import BaseModel

from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

# ── Ensure project root is on sys.path ────────────────────────────────
_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from utils.config_loader import settings
from utils.logger import get_logger, setup_logging
from utils.db import (
    init_db,
    create_user,
    get_user_by_username,
    get_user_by_id,
    save_cv_profile,
    get_cv_profile,
    upsert_job,
    get_jobs_for_user,
    get_job_by_id,
    delete_jobs_for_user,
    count_jobs_for_user,
    save_feedback,
    get_feedback_for_job,
    create_search_session,
    update_search_session,
    get_search_session,
    get_latest_session,
)
from utils.security import (
    hash_password,
    verify_password,
    create_session_token,
    decode_session_token,
)
from utils.cv_parser import parse_cv, get_embedding
from utils.file_reader import extract_text
from matcher.similarity import batch_score_jobs
from matcher.filters import categorize_jobs, filter_jobs_by_threshold
from matcher.reinforcement import update_threshold_from_feedback
from matcher.summarizer import batch_summarize
from scrapers import (
    SCRAPER_REGISTRY,
    resolve_scrapers,
    get_scraper_status,
    run_scraper_with_fallback,
    deduplicate_jobs,
)


# ── Initialise logging ────────────────────────────────────────────────
setup_logging()
log = get_logger("app")

# ── Create FastAPI app ────────────────────────────────────────────────
app = FastAPI(title=settings.app.title, debug=settings.app.debug)
templates = Jinja2Templates(directory=str(_ROOT / "ui" / "templates"))

SESSION_COOKIE = "job_agent_session"

limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter


# ══════════════════════════════════════════════════════════════════════
#  STARTUP
# ══════════════════════════════════════════════════════════════════════
@app.on_event("startup")
async def on_startup():
    """Initialise database on application start."""
    init_db()
    log.info("Application started: %s", settings.app.title)


class CsrfSettings(BaseModel):
    secret_key: str = settings.app_secret_key
    cookie_samesite: str = "lax"

@CsrfProtect.load_config
def get_csrf_config():
    return CsrfSettings()


# ══════════════════════════════════════════════════════════════════════
#  AUTH HELPERS
# ══════════════════════════════════════════════════════════════════════
def _get_current_user(request: Request) -> Optional[Dict[str, Any]]:
    """Extract user from signed session cookie. Returns None if invalid."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    uid = decode_session_token(token)
    if uid is None:
        return None
    return get_user_by_id(uid)


def _set_session_cookie(response, user_id: int):
    """Attach a signed session cookie to the response."""
    token = create_session_token(user_id)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 7,  # 7 days
    )


def _ctx(request: Request, user: Optional[Dict] = None, **kwargs) -> dict:
    """Build a Jinja2 template context dict with common variables."""
    ctx = {"request": request, "user": user}
    ctx.update(kwargs)
    return ctx


def _get_job_counts(user_id: int) -> Dict[str, int]:
    """Count jobs by category for the dashboard summary."""
    all_jobs = get_jobs_for_user(user_id, min_score=0.0, limit=9999)
    counts = {"fit": 0, "stretch": 0, "creative": 0}
    for j in all_jobs:
        cat = j.get("category", "Creative").lower()
        if cat in counts:
            counts[cat] += 1
    return counts


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return templates.TemplateResponse(
        "login.html",
        _ctx(request, error="Too many attempts. Please wait and try again."),
        status_code=429,
    )


# ══════════════════════════════════════════════════════════════════════
#  AUTH ROUTES
# ══════════════════════════════════════════════════════════════════════
@app.get("/", response_class=HTMLResponse)
@limiter.limit("10/minute")
async def index(request: Request):
    """Root redirect: logged-in users go to dashboard, others to login."""
    user = _get_current_user(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=302)
    return RedirectResponse(url="/login", status_code=302)


@app.get("/login", response_class=HTMLResponse)
@limiter.limit("10/minute")
async def login_page(request: Request):
    """Render the login form."""
    user = _get_current_user(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=302)
    return templates.TemplateResponse("login.html", _ctx(request))


@app.post("/login", response_class=HTMLResponse)
@limiter.limit("10/minute")
async def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
):
    """Process login form submission."""
    db_user = get_user_by_username(username.strip())
    if not db_user or not verify_password(password, db_user["password_hash"]):
        log.warning("Failed login attempt for user: %s", username[:20])
        return templates.TemplateResponse(
            "login.html",
            _ctx(request, error="Invalid username or password."),
        )
    log.info("User logged in: id=%s", db_user["id"])
    response = RedirectResponse(url="/dashboard", status_code=302)
    _set_session_cookie(response, db_user["id"])
    return response


@app.get("/register", response_class=HTMLResponse)
@limiter.limit("10/minute")
async def register_page(request: Request):
    """Render the registration form."""
    user = _get_current_user(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=302)
    return templates.TemplateResponse("register.html", _ctx(request))


@app.post("/register", response_class=HTMLResponse)
@limiter.limit("10/minute")
async def register_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    password2: str = Form(...),
):
    """Process registration form submission."""
    username = username.strip()
    errors = []

    if len(username) < 3:
        errors.append("Username must be at least 3 characters.")
    if len(password) < 6:
        errors.append("Password must be at least 6 characters.")
    if password != password2:
        errors.append("Passwords do not match.")
    if get_user_by_username(username):
        errors.append("Username already taken.")

    if errors:
        return templates.TemplateResponse(
            "register.html",
            _ctx(request, error=" ".join(errors)),
        )

    pw_hash = hash_password(password)
    uid = create_user(username, pw_hash)
    log.info("New user registered: id=%s", uid)

    response = RedirectResponse(url="/dashboard", status_code=302)
    _set_session_cookie(response, uid)
    return response


@app.get("/logout")
@limiter.limit("10/minute")
async def logout(request: Request):
    """Clear session cookie and redirect to login."""
    response = RedirectResponse(url="/login", status_code=302)
    response.delete_cookie(SESSION_COOKIE)
    log.info("User logged out")
    return response


# ══════════════════════════════════════════════════════════════════════
#  DASHBOARD
# ══════════════════════════════════════════════════════════════════════
@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    """Render the main dashboard with CV info and search controls."""
    user = _get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    profile = get_cv_profile(user["id"])
    parsed = {}
    if profile and profile.get("parsed_json"):
        try:
            parsed = json.loads(profile["parsed_json"])
        except json.JSONDecodeError:
            parsed = {}

    session_info = get_latest_session(user["id"])
    job_counts = _get_job_counts(user["id"])

    # Extract last search keywords for form pre-fill
    search_keywords = ""
    search_location = ""
    if session_info and session_info.get("query_keywords"):
        parts = session_info["query_keywords"].split("|", 1)
        search_keywords = parts[0] if parts else ""
        search_location = parts[1] if len(parts) > 1 else ""

    flash_msg = request.query_params.get("msg")
    flash_type = request.query_params.get("msg_type", "info")

    return templates.TemplateResponse(
        "dashboard.html",
        _ctx(
            request,
            user=user,
            profile=profile,
            parsed=parsed,
            session_info=session_info,
            job_counts=job_counts,
            search_keywords=search_keywords,
            search_location=search_location,
            flash_msg=flash_msg,
            flash_type=flash_type,
        ),
    )


# ══════════════════════════════════════════════════════════════════════
#  CV UPLOAD
# ══════════════════════════════════════════════════════════════════════
@app.post("/upload-cv")
async def upload_cv(request: Request, cv_file: UploadFile = File(...)):
    """Handle CV file upload: read, extract text, parse, embed, store."""
    user = _get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    log.info("CV upload started: filename=%s user_id=%s", cv_file.filename, user["id"])

    # Read file bytes
    try:
        raw_bytes = await cv_file.read()
    except Exception as exc:
        log.error("Failed to read uploaded file: %s", exc)
        return RedirectResponse(
            url="/dashboard?msg=Failed+to+read+file&msg_type=danger",
            status_code=302,
        )

    # Check file size (max 10MB)
    max_size = 10 * 1024 * 1024
    if len(raw_bytes) > max_size:
        return RedirectResponse(
            url="/dashboard?msg=File+too+large.+Maximum+10MB.&msg_type=danger",
            status_code=302,
        )

    # Extract text based on file type
    filename = cv_file.filename or "unknown.txt"
    raw_text = extract_text(filename, raw_bytes)

    if not raw_text or not raw_text.strip():
        return RedirectResponse(
            url="/dashboard?msg=Could+not+extract+text+from+file&msg_type=warning",
            status_code=302,
        )

    # Parse CV
    parsed = parse_cv(raw_text)
    parsed_json = json.dumps(parsed, ensure_ascii=False)

    # Build embedding
    embed_text_parts = []
    embed_text_parts.extend(parsed.get("skills", []))
    embed_text_parts.extend(parsed.get("keywords", []))
    if parsed.get("summary"):
        embed_text_parts.append(parsed["summary"])
    if parsed.get("desired_roles"):
        embed_text_parts.extend(parsed["desired_roles"])
    embed_text = " ".join(embed_text_parts)

    embedding = get_embedding(embed_text)
    embedding_json = json.dumps(embedding)

    save_cv_profile(
        user_id=user["id"],
        filename=filename,
        raw_text=raw_text,
        parsed_json=parsed_json,
        embedding_json=embedding_json,
    )

    log.info("CV parsed and saved for user %s", user["id"])
    return RedirectResponse(
        url="/dashboard?msg=CV+uploaded+and+parsed+successfully&msg_type=success",
        status_code=302,
    )


# ══════════════════════════════════════════════════════════════════════
#  PROFILE EDIT PAGE
# ══════════════════════════════════════════════════════════════════════
@app.get("/edit-profile", response_class=HTMLResponse)
async def edit_profile_page(request: Request):
    """Render the profile editor with current parsed data."""
    user = _get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    profile = get_cv_profile(user["id"])
    parsed = {}
    if profile and profile.get("parsed_json"):
        try:
            parsed = json.loads(profile["parsed_json"])
        except json.JSONDecodeError:
            parsed = {}

    flash_msg = request.query_params.get("msg")
    flash_type = request.query_params.get("msg_type", "info")

    return templates.TemplateResponse(
        "profile_edit.html",
        _ctx(
            request,
            user=user,
            profile=profile,
            parsed=parsed,
            flash_msg=flash_msg,
            flash_type=flash_type,
        ),
    )


# ══════════════════════════════════════════════════════════════════════
#  SAVE EDITED PROFILE
# ══════════════════════════════════════════════════════════════════════
@app.post("/save-profile")
async def save_profile(
    request: Request,
    summary: str = Form(""),
    skills: str = Form("[]"),
    keywords: str = Form("[]"),
    desired_roles: str = Form("[]"),
    certifications: str = Form("[]"),
    languages: str = Form("[]"),
    experience: str = Form("[]"),
    education: str = Form("[]"),
):
    """Save the user-edited profile and recompute embeddings."""
    user = _get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    profile = get_cv_profile(user["id"])
    if not profile:
        return RedirectResponse(
            url="/dashboard?msg=No+CV+found.+Upload+first.&msg_type=warning",
            status_code=302,
        )

    log.info("Saving edited profile for user %s", user["id"])

    # Parse the JSON strings from hidden form fields
    def safe_json_parse(raw: str, default):
        try:
            result = json.loads(raw)
            if isinstance(result, list):
                return result
            return default
        except (json.JSONDecodeError, TypeError):
            return default

    skills_list = safe_json_parse(skills, [])
    keywords_list = safe_json_parse(keywords, [])
    roles_list = safe_json_parse(desired_roles, [])
    certs_list = safe_json_parse(certifications, [])
    langs_list = safe_json_parse(languages, [])
    exp_list = safe_json_parse(experience, [])
    edu_list = safe_json_parse(education, [])

    # Load existing parsed data to preserve fields we don't edit
    try:
        existing_parsed = json.loads(profile["parsed_json"])
    except (json.JSONDecodeError, TypeError):
        existing_parsed = {}

    # Build updated parsed profile
    updated_parsed = {
        "name": existing_parsed.get("name"),
        "email": existing_parsed.get("email"),
        "phone": existing_parsed.get("phone"),
        "summary": summary.strip(),
        "skills": skills_list,
        "keywords": keywords_list,
        "desired_roles": roles_list,
        "certifications": certs_list,
        "languages": langs_list,
        "experience": exp_list,
        "education": edu_list,
    }

    updated_parsed_json = json.dumps(updated_parsed, ensure_ascii=False)

    # Recompute embedding from updated skills + keywords + summary + roles
    embed_parts = []
    embed_parts.extend(skills_list)
    embed_parts.extend(keywords_list)
    embed_parts.extend(roles_list)
    embed_parts.extend(certs_list)
    if summary.strip():
        embed_parts.append(summary.strip())
    # Add experience titles and companies for richer embedding
    for exp in exp_list:
        if exp.get("title"):
            embed_parts.append(exp["title"])
        if exp.get("company"):
            embed_parts.append(exp["company"])

    embed_text = " ".join(embed_parts)
    embedding = get_embedding(embed_text)
    embedding_json = json.dumps(embedding)

    # Save to database
    save_cv_profile(
        user_id=user["id"],
        filename=profile.get("filename", "edited"),
        raw_text=profile.get("raw_text", ""),
        parsed_json=updated_parsed_json,
        embedding_json=embedding_json,
    )

    log.info(
        "Profile finalized for user %s: %d skills, %d keywords, %d roles, %d experience",
        user["id"], len(skills_list), len(keywords_list),
        len(roles_list), len(exp_list),
    )

    return RedirectResponse(
        url="/dashboard?msg=Profile+saved+and+finalized+successfully&msg_type=success",
        status_code=302,
    )


@app.post("/api/save-profile")
async def api_save_profile(request: Request):
    """Save edited profile via JSON API."""
    user = _get_current_user(request)
    if not user:
        return JSONResponse(
            {"status": "error", "detail": "Not authenticated"},
            status_code=401,
        )

    profile = get_cv_profile(user["id"])
    if not profile:
        return JSONResponse(
            {"status": "error", "detail": "No CV profile found"},
            status_code=404,
        )

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            {"status": "error", "detail": "Invalid JSON body"},
            status_code=400,
        )

    # Load existing to preserve unedited fields
    try:
        existing = json.loads(profile["parsed_json"])
    except (json.JSONDecodeError, TypeError):
        existing = {}

    # Merge: use provided fields, fall back to existing
    updated = {
        "name": existing.get("name"),
        "email": existing.get("email"),
        "phone": existing.get("phone"),
        "summary": body.get("summary", existing.get("summary", "")),
        "skills": body.get("skills", existing.get("skills", [])),
        "keywords": body.get("keywords", existing.get("keywords", [])),
        "desired_roles": body.get("desired_roles", existing.get("desired_roles", [])),
        "certifications": body.get("certifications", existing.get("certifications", [])),
        "languages": body.get("languages", existing.get("languages", [])),
        "experience": body.get("experience", existing.get("experience", [])),
        "education": body.get("education", existing.get("education", [])),
    }

    updated_json = json.dumps(updated, ensure_ascii=False)

    # Recompute embedding
    embed_parts = []
    embed_parts.extend(updated.get("skills", []))
    embed_parts.extend(updated.get("keywords", []))
    embed_parts.extend(updated.get("desired_roles", []))
    embed_parts.extend(updated.get("certifications", []))
    if updated.get("summary"):
        embed_parts.append(updated["summary"])
    for exp in updated.get("experience", []):
        if exp.get("title"):
            embed_parts.append(exp["title"])
        if exp.get("company"):
            embed_parts.append(exp["company"])

    embed_text = " ".join(str(p) for p in embed_parts if p)
    embedding = get_embedding(embed_text)
    embedding_json = json.dumps(embedding)

    save_cv_profile(
        user_id=user["id"],
        filename=profile.get("filename", "api-edited"),
        raw_text=profile.get("raw_text", ""),
        parsed_json=updated_json,
        embedding_json=embedding_json,
    )

    log.info("Profile saved via API for user %s", user["id"])

    # Return the saved profile (without PII)
    safe_profile = dict(updated)
    safe_profile.pop("name", None)
    safe_profile.pop("email", None)
    safe_profile.pop("phone", None)

    return JSONResponse({
        "status": "ok",
        "message": "Profile saved and embedding recomputed",
        "profile": safe_profile,
        "embedding_dimensions": len(embedding),
    })


# ══════════════════════════════════════════════════════════════════════
#  RE-PARSE ORIGINAL CV TEXT
# ══════════════════════════════════════════════════════════════════════
@app.get("/reparse-cv")
async def reparse_cv(request: Request):
    """Re-parse the original CV text, discarding any manual edits."""
    user = _get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    profile = get_cv_profile(user["id"])
    if not profile or not profile.get("raw_text"):
        return RedirectResponse(
            url="/dashboard?msg=No+CV+text+found.+Upload+again.&msg_type=warning",
            status_code=302,
        )

    log.info("Re-parsing original CV for user %s", user["id"])

    raw_text = profile["raw_text"]

    # Re-parse
    parsed = parse_cv(raw_text)
    parsed_json = json.dumps(parsed, ensure_ascii=False)

    # Re-embed
    embed_parts = []
    embed_parts.extend(parsed.get("skills", []))
    embed_parts.extend(parsed.get("keywords", []))
    embed_parts.extend(parsed.get("desired_roles", []))
    if parsed.get("summary"):
        embed_parts.append(parsed["summary"])
    embed_text = " ".join(embed_parts)
    embedding = get_embedding(embed_text)
    embedding_json = json.dumps(embedding)

    save_cv_profile(
        user_id=user["id"],
        filename=profile.get("filename", "reparsed"),
        raw_text=raw_text,
        parsed_json=parsed_json,
        embedding_json=embedding_json,
    )

    log.info("CV re-parsed for user %s", user["id"])

    return RedirectResponse(
        url="/edit-profile?msg=CV+re-parsed+from+original+text&msg_type=info",
        status_code=302,
    )


# ══════════════════════════════════════════════════════════════════════
#  BACKGROUND SEARCH WORKER — full scoring/categorization pipeline
# ══════════════════════════════════════════════════════════════════════

    """
    Background task that executes the full job-matching pipeline:

    1. Run all active scrapers to collect raw job listings.
    2. Score every job using semantic similarity + keyword overlap.
    3. Update the user's reinforcement threshold from past feedback.
    4. Filter jobs below the effective threshold.
    5. Categorize remaining jobs as Fit / Stretch / Creative.
    6. Generate AI summaries for top matches (fallback for the rest).
    7. Store all matched jobs in the database.
    8. Update the search session status.
    """


async def _run_search_worker(
    user_id: int,
    session_id: int,
    keywords: List[str],
    location: str,
    cv_embedding: List[float],
    cv_keywords: List[str],
    cv_summary: str,
):
    """Background worker with top-level error catching."""
    try:
        await _run_search_pipeline(
            user_id, session_id, keywords, location,
            cv_embedding, cv_keywords, cv_summary,
        )
    except Exception as exc:
        log.error("Search worker crashed: %s", exc, exc_info=True)
        update_search_session(session_id, "error", 0)


async def _run_search_pipeline(
    user_id: int,
    session_id: int,
    keywords: List[str],
    location: str,
    cv_embedding: List[float],
    cv_keywords: List[str],
    cv_summary: str,
):
    """The actual search and scoring pipeline."""
    log.info(
        "Search pipeline started: session=%s user=%s keywords=%s location='%s'",
        session_id, user_id, keywords, location,
    )
    update_search_session(session_id, "running")

    # ── Stage 1: Resolve and run scrapers ─────────────────────────
    all_raw_jobs: List[Dict[str, Any]] = []
    active_scrapers = resolve_scrapers()
    max_per_source = settings.scrapers.max_results_per_source
    scraper_report: List[Dict[str, Any]] = []
    used_scrapers: set = set()

    log.info("Resolved scrapers: %s (max %d per source)", active_scrapers, max_per_source)

    for scraper_name in active_scrapers:
        actual_name, jobs = await run_scraper_with_fallback(
            scraper_name=scraper_name,
            keywords=keywords,
            location=location,
            max_results=max_per_source,
            max_retries=3,
            already_used=used_scrapers,
        )

        scraper_report.append({
            "requested": scraper_name,
            "actual": actual_name,
            "used_fallback": actual_name != scraper_name,
            "skipped_duplicate": len(jobs) == 0 and actual_name in used_scrapers,
            "count": len(jobs),
        })

        all_raw_jobs.extend(jobs)
        log.info(
            "Scraper '%s' (actual: '%s') returned %d jobs (total: %d)",
            scraper_name, actual_name, len(jobs), len(all_raw_jobs),
        )
        update_search_session(session_id, "running", len(all_raw_jobs))

    # ── Deduplicate across all sources ────────────────────────────
    before_dedup = len(all_raw_jobs)
    all_raw_jobs = deduplicate_jobs(all_raw_jobs)
    log.info(
        "Deduplication: %d → %d jobs",
        before_dedup, len(all_raw_jobs),
    )

    # Log scraper report
    for report in scraper_report:
        if report["skipped_duplicate"]:
            log.info(
                "Scraper report: '%s' skipped (fallback '%s' already used)",
                report["requested"], report["actual"],
            )
        elif report["used_fallback"]:
            log.info(
                "Scraper report: '%s' → fell back to '%s' (%d jobs)",
                report["requested"], report["actual"], report["count"],
            )
        else:
            log.info(
                "Scraper report: '%s' succeeded directly (%d jobs)",
                report["requested"], report["count"],
            )

    if not all_raw_jobs:
        log.warning("No jobs found from any scraper (including fallbacks)")
        update_search_session(session_id, "done", 0)
        return

    log.info("Total unique jobs to score: %d", len(all_raw_jobs))

    # ── Stage 2: Score every job ──────────────────────────────────
    log.info("Stage 2: Scoring %d jobs against CV profile", len(all_raw_jobs))

    try:
        scored_jobs = batch_score_jobs(
            cv_embedding=cv_embedding,
            cv_keywords=cv_keywords,
            jobs=all_raw_jobs,
        )
    except Exception as exc:
        log.error("Batch scoring failed: %s", exc)
        update_search_session(session_id, "error", 0)
        return

    log.info(
        "Stage 2 complete: scored %d jobs. Score range: %.4f - %.4f",
        len(scored_jobs),
        scored_jobs[-1]["match_score"] if scored_jobs else 0.0,
        scored_jobs[0]["match_score"] if scored_jobs else 0.0,
    )

    # ── Stage 3: Update reinforcement threshold ──────────────────
    log.info("Stage 3: Updating reinforcement threshold for user %s", user_id)

    try:
        effective_threshold = update_threshold_from_feedback(user_id)
        log.info("Effective threshold for user %s: %.4f", user_id, effective_threshold)
    except Exception as exc:
        log.warning("Reinforcement update failed (%s), using default", exc)
        effective_threshold = settings.matching.similarity_threshold

    # ── Stage 4: Filter jobs below threshold ─────────────────────
    log.info("Stage 4: Filtering %d jobs with threshold %.4f",
             len(scored_jobs), effective_threshold)

    try:
        filtered_jobs = filter_jobs_by_threshold(
            jobs=scored_jobs,
            user_id=user_id,
            min_score=effective_threshold,
        )
    except Exception as exc:
        log.warning("Filtering failed (%s), keeping all", exc)
        filtered_jobs = scored_jobs

    if not filtered_jobs and scored_jobs:
        log.info("All jobs filtered out; keeping all %d jobs", len(scored_jobs))
        filtered_jobs = scored_jobs

    log.info("Stage 4 complete: %d jobs after filtering", len(filtered_jobs))

    # ── Stage 5: Categorize ──────────────────────────────────────
    log.info("Stage 5: Categorizing %d jobs", len(filtered_jobs))

    try:
        categorized_jobs = categorize_jobs(jobs=filtered_jobs, user_id=user_id)
    except Exception as exc:
        log.warning("Categorization failed (%s), defaulting to Unknown", exc)
        for job in filtered_jobs:
            job["category"] = "Unknown"
        categorized_jobs = filtered_jobs

    cat_counts = {}
    for j in categorized_jobs:
        c = j.get("category", "Unknown")
        cat_counts[c] = cat_counts.get(c, 0) + 1
    log.info("Stage 5 complete: categories = %s", cat_counts)

    # ── Stage 6: Summarize ───────────────────────────────────────
    max_ai = min(10, len(categorized_jobs))
    log.info("Stage 6: Summarizing %d jobs (AI limit=%d)", len(categorized_jobs), max_ai)

    try:
        summarized_jobs = batch_summarize(
            jobs=categorized_jobs,
            cv_summary=cv_summary,
            max_ai_summaries=max_ai,
        )
    except Exception as exc:
        log.warning("Summarization failed (%s), using description snippets", exc)
        for job in categorized_jobs:
            desc = job.get("description", "")
            job["summary"] = desc[:300] + ("..." if len(desc) > 300 else "")
        summarized_jobs = categorized_jobs

    log.info("Stage 6 complete: %d jobs summarized", len(summarized_jobs))

    # ── Stage 7: Store results ───────────────────────────────────
    log.info("Stage 7: Storing %d jobs in database", len(summarized_jobs))

    try:
        delete_jobs_for_user(user_id)
    except Exception as exc:
        log.warning("Failed to clear old jobs: %s", exc)

    stored_count = 0
    failed_count = 0
    for job in summarized_jobs:
        try:
            upsert_job(user_id, job)
            stored_count += 1
        except Exception as exc:
            failed_count += 1
            log.error("Failed to store job '%s': %s",
                      job.get("title", "?")[:50], exc)

    # ── Stage 8: Finalise ────────────────────────────────────────
    update_search_session(session_id, "done", stored_count)

    log.info(
        "Search worker completed: session=%s stored=%d failed=%d "
        "categories=%s threshold=%.4f scraper_report=%s",
        session_id, stored_count, failed_count,
        cat_counts, effective_threshold, scraper_report,
    )


# ══════════════════════════════════════════════════════════════════════
#  JOB SEARCH ROUTE
# ══════════════════════════════════════════════════════════════════════
@app.post("/search-jobs")
async def search_jobs(
    request: Request,
    background_tasks: BackgroundTasks,
    keywords: str = Form(...),
    location: str = Form(""),
):
    """Initiate a background job search from the dashboard form."""
    user = _get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    profile = get_cv_profile(user["id"])
    if not profile:
        return RedirectResponse(
            url="/dashboard?msg=Please+upload+your+CV+first&msg_type=warning",
            status_code=302,
        )

    try:
        cv_embedding = json.loads(profile["embedding_json"])
    except (json.JSONDecodeError, TypeError):
        cv_embedding = []

    try:
        parsed = json.loads(profile["parsed_json"])
    except (json.JSONDecodeError, TypeError):
        parsed = {}

    cv_keywords = parsed.get("keywords", []) + parsed.get("skills", [])
    cv_summary = parsed.get("summary", "")

    keyword_list = [k.strip() for k in keywords.replace(",", " ").split() if k.strip()]
    if not keyword_list:
        keyword_list = [keywords.strip()]

    # Store both keywords and location in the session record
    # using pipe delimiter so we can split them later
    session_query = keywords.strip()
    if location.strip():
        session_query = f"{session_query}|{location.strip()}"

    session_id = create_search_session(user["id"], session_query)

    background_tasks.add_task(
        _run_search_worker,
        user["id"],
        session_id,
        keyword_list,
        location.strip(),
        cv_embedding,
        cv_keywords,
        cv_summary,
    )

    log.info(
        "Search initiated: session=%s user=%s keywords='%s' location='%s'",
        session_id, user["id"], keywords, location,
    )

    return RedirectResponse(url="/results?polling=1", status_code=302)


# ══════════════════════════════════════════════════════════════════════
#  RESULTS PAGE
# ══════════════════════════════════════════════════════════════════════
@app.get("/results", response_class=HTMLResponse)
async def results_page(
    request: Request,
    category: Optional[str] = Query(None),
    polling: Optional[str] = Query(None),
):
    """Render matched job results with category filters and feedback buttons."""
    user = _get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    user_id = user["id"]

    # Fetch all jobs for category counts
    all_jobs = get_jobs_for_user(user_id, min_score=0.0, limit=9999)
    fit_count = sum(1 for j in all_jobs if j.get("category") == "Fit")
    stretch_count = sum(1 for j in all_jobs if j.get("category") == "Stretch")
    creative_count = sum(1 for j in all_jobs if j.get("category") == "Creative")
    total_count = len(all_jobs)

    # Filter display list by selected category
    if category and category in ("Fit", "Stretch", "Creative"):
        display_jobs = [j for j in all_jobs if j.get("category") == category]
    else:
        display_jobs = all_jobs
        category = None

    # Attach existing user feedback to each job for button highlighting
    for job in display_jobs:
        fb = get_feedback_for_job(user_id, job["id"])
        job["user_feedback"] = fb["rating"] if fb else 0

    # Get search session status for progressive polling
    session = get_latest_session(user_id)
    session_status = session["status"] if session else ""

    return templates.TemplateResponse(
        "results.html",
        _ctx(
            request,
            user=user,
            jobs=display_jobs,
            active_category=category,
            total_count=total_count,
            fit_count=fit_count,
            stretch_count=stretch_count,
            creative_count=creative_count,
            session_status=session_status,
        ),
    )


# ══════════════════════════════════════════════════════════════════════
#  API: FEEDBACK (AJAX endpoint for thumbs up/down)
# ══════════════════════════════════════════════════════════════════════
@app.post("/api/feedback")
async def api_feedback(request: Request):
    """
    Accept user feedback on a job match.
    POST JSON body: {"job_id": int, "rating": 1 or -1}

    After storing the feedback, recalculates the user's reinforcement
    threshold so future searches adapt to their preferences.
    """
    user = _get_current_user(request)
    if not user:
        return JSONResponse(
            {"status": "error", "detail": "Not authenticated"},
            status_code=401,
        )

    # Parse request body
    try:
        body = await request.json()
        job_id = int(body["job_id"])
        rating = int(body["rating"])
    except (KeyError, ValueError, TypeError) as exc:
        return JSONResponse(
            {"status": "error", "detail": f"Invalid payload: {exc}"},
            status_code=400,
        )

    # Validate rating value
    if rating not in (1, -1):
        return JSONResponse(
            {"status": "error", "detail": "Rating must be 1 or -1"},
            status_code=400,
        )

    # Validate job exists and belongs to this user
    job = get_job_by_id(job_id)
    if not job or job["user_id"] != user["id"]:
        return JSONResponse(
            {"status": "error", "detail": "Job not found"},
            status_code=404,
        )

    # Store the feedback (replaces any prior feedback on this job)
    save_feedback(user["id"], job_id, rating)

    # Recalculate reinforcement threshold from all recent feedback
    try:
        new_threshold = update_threshold_from_feedback(user["id"])
        log.info(
            "Feedback processed: user=%s job=%s rating=%s new_threshold=%.4f",
            user["id"], job_id, rating, new_threshold,
        )
    except Exception as exc:
        log.error("Reinforcement update failed after feedback: %s", exc)

    return JSONResponse({
        "status": "ok",
        "job_id": job_id,
        "rating": rating,
    })


# ══════════════════════════════════════════════════════════════════════
#  API: SEARCH STATUS (progressive polling from results page)
# ══════════════════════════════════════════════════════════════════════
@app.get("/api/search-status")
async def api_search_status(request: Request):
    """
    Returns the current status of the user's latest search session.
    Used by the results page JavaScript to poll for completion.
    """
    user = _get_current_user(request)
    if not user:
        return JSONResponse(
            {"status": "error", "detail": "Not authenticated"},
            status_code=401,
        )

    session = get_latest_session(user["id"])
    if not session:
        return JSONResponse({
            "status": "none",
            "total_found": 0,
            "session_id": None,
        })

    # Include live job count for real-time progress display
    current_count = count_jobs_for_user(user["id"])

    return JSONResponse({
        "status": session["status"],
        "total_found": max(session["total_found"], current_count),
        "session_id": session["id"],
        "query_keywords": session.get("query_keywords", ""),
        "started_at": session.get("started_at", ""),
        "finished_at": session.get("finished_at"),
    })


# ══════════════════════════════════════════════════════════════════════
#  API: JOB DETAIL (JSON endpoint for individual job data)
# ══════════════════════════════════════════════════════════════════════
@app.get("/api/job/{job_id}")
async def api_job_detail(request: Request, job_id: int):
    """Return full details for a single job match."""
    user = _get_current_user(request)
    if not user:
        return JSONResponse(
            {"status": "error", "detail": "Not authenticated"},
            status_code=401,
        )

    job = get_job_by_id(job_id)
    if not job or job["user_id"] != user["id"]:
        return JSONResponse(
            {"status": "error", "detail": "Job not found"},
            status_code=404,
        )

    # Remove the large embedding field from the response
    job_data = dict(job)
    job_data.pop("embedding_json", None)

    # Attach user feedback
    fb = get_feedback_for_job(user["id"], job_id)
    job_data["user_feedback"] = fb["rating"] if fb else 0

    return JSONResponse({"status": "ok", "job": job_data})


# ══════════════════════════════════════════════════════════════════════
#  API: USER PROFILE (JSON endpoint for parsed CV data)
# ══════════════════════════════════════════════════════════════════════
@app.get("/api/profile")
async def api_profile(request: Request):
    """Return the current user's parsed CV profile (no PII)."""
    user = _get_current_user(request)
    if not user:
        return JSONResponse(
            {"status": "error", "detail": "Not authenticated"},
            status_code=401,
        )

    profile = get_cv_profile(user["id"])
    if not profile:
        return JSONResponse({"status": "ok", "profile": None})

    result = {
        "id": profile["id"],
        "filename": profile["filename"],
        "uploaded_at": profile["uploaded_at"],
        "parsed": {},
    }

    try:
        parsed = json.loads(profile["parsed_json"])
        # Strip PII from API response
        parsed.pop("email", None)
        parsed.pop("phone", None)
        parsed.pop("name", None)
        result["parsed"] = parsed
    except (json.JSONDecodeError, TypeError):
        pass

    return JSONResponse({"status": "ok", "profile": result})


# ══════════════════════════════════════════════════════════════════════
#  API: EXPORT RESULTS (download matched jobs as JSON)
# ══════════════════════════════════════════════════════════════════════
@app.get("/api/export")
async def api_export(request: Request):
    """Export all matched jobs for the current user as JSON."""
    user = _get_current_user(request)
    if not user:
        return JSONResponse(
            {"status": "error", "detail": "Not authenticated"},
            status_code=401,
        )

    jobs = get_jobs_for_user(user["id"], min_score=0.0, limit=9999)

    export_data = []
    for j in jobs:
        export_data.append({
            "title": j["title"],
            "company": j["company"],
            "location": j["location"],
            "source": j["source"],
            "url": j["url"],
            "match_score": j["match_score"],
            "semantic_score": j["semantic_score"],
            "keyword_score": j["keyword_score"],
            "category": j["category"],
            "summary": j["summary"],
            "scraped_at": j.get("scraped_at", ""),
        })

    return JSONResponse({
        "status": "ok",
        "count": len(export_data),
        "jobs": export_data,
    })


# ══════════════════════════════════════════════════════════════════════
#  API: EXPORT RESULTS AS CSV
# ══════════════════════════════════════════════════════════════════════
@app.get("/api/export-csv")
async def api_export_csv(request: Request):
    """Export all matched jobs as a downloadable CSV file."""
    import csv
    import io

    user = _get_current_user(request)
    if not user:
        return JSONResponse(
            {"status": "error", "detail": "Not authenticated"},
            status_code=401,
        )

    jobs = get_jobs_for_user(user["id"], min_score=0.0, limit=9999)

    output = io.StringIO()
    writer = csv.writer(output)

    # Header row
    writer.writerow([
        "Title", "Company", "Location", "Source", "URL",
        "Match Score", "Semantic Score", "Keyword Score",
        "Category", "Summary", "Scraped At",
    ])

    for j in jobs:
        writer.writerow([
            j.get("title", ""),
            j.get("company", ""),
            j.get("location", ""),
            j.get("source", ""),
            j.get("url", ""),
            round(j.get("match_score", 0.0), 4),
            round(j.get("semantic_score", 0.0), 4),
            round(j.get("keyword_score", 0.0), 4),
            j.get("category", ""),
            j.get("summary", "").replace("\n", " "),
            j.get("scraped_at", ""),
        ])

    csv_content = output.getvalue()
    output.close()

    from fastapi.responses import Response

    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=job_matches.csv",
        },
    )


# ══════════════════════════════════════════════════════════════════════
#  API: CLEAR ALL JOBS
# ══════════════════════════════════════════════════════════════════════
@app.post("/api/clear-jobs")
async def api_clear_jobs(request: Request):
    """Delete all stored job results for the current user."""
    user = _get_current_user(request)
    if not user:
        return JSONResponse(
            {"status": "error", "detail": "Not authenticated"},
            status_code=401,
        )

    deleted = delete_jobs_for_user(user["id"])
    log.info("Cleared %d jobs for user %s", deleted, user["id"])
    return JSONResponse({"status": "ok", "deleted": deleted})


# ══════════════════════════════════════════════════════════════════════
#  API: FEEDBACK STATS (view feedback history)
# ══════════════════════════════════════════════════════════════════════
@app.get("/api/feedback-stats")
async def api_feedback_stats(request: Request):
    """Return summary of user's feedback history and current threshold."""
    from utils.db import get_feedback_for_user, get_reinforcement_threshold

    user = _get_current_user(request)
    if not user:
        return JSONResponse(
            {"status": "error", "detail": "Not authenticated"},
            status_code=401,
        )

    user_id = user["id"]
    feedback_rows = get_feedback_for_user(user_id, days=90)

    total = len(feedback_rows)
    positive = sum(1 for f in feedback_rows if f["rating"] > 0)
    negative = sum(1 for f in feedback_rows if f["rating"] < 0)

    current_threshold = get_reinforcement_threshold(user_id)
    default_threshold = settings.matching.similarity_threshold

    # Average match score of positively and negatively rated jobs
    pos_scores = [f["match_score"] for f in feedback_rows if f["rating"] > 0]
    neg_scores = [f["match_score"] for f in feedback_rows if f["rating"] < 0]

    avg_pos = sum(pos_scores) / len(pos_scores) if pos_scores else 0.0
    avg_neg = sum(neg_scores) / len(neg_scores) if neg_scores else 0.0

    return JSONResponse({
        "status": "ok",
        "total_feedback": total,
        "positive": positive,
        "negative": negative,
        "avg_positive_score": round(avg_pos, 4),
        "avg_negative_score": round(avg_neg, 4),
        "current_threshold": round(current_threshold, 4) if current_threshold else None,
        "default_threshold": round(default_threshold, 4),
        "threshold_adjusted": current_threshold is not None,
    })


# ══════════════════════════════════════════════════════════════════════
#  API: RE-SCORE EXISTING JOBS (after feedback changes threshold)
# ══════════════════════════════════════════════════════════════════════
@app.post("/api/rescore")
async def api_rescore(request: Request):
    """
    Re-categorize existing jobs using the updated reinforcement threshold.
    Does NOT re-run scrapers or re-compute embeddings — only updates
    the category labels based on the current threshold.
    """
    user = _get_current_user(request)
    if not user:
        return JSONResponse(
            {"status": "error", "detail": "Not authenticated"},
            status_code=401,
        )

    user_id = user["id"]
    jobs = get_jobs_for_user(user_id, min_score=0.0, limit=9999)

    if not jobs:
        return JSONResponse({
            "status": "ok",
            "message": "No jobs to re-score",
            "updated": 0,
        })

    # Convert sqlite Row dicts to mutable dicts for categorization
    job_dicts = [dict(j) for j in jobs]

    # Re-categorize with current reinforcement threshold
    try:
        recategorized = categorize_jobs(job_dicts, user_id)
    except Exception as exc:
        log.error("Re-categorization failed: %s", exc)
        return JSONResponse(
            {"status": "error", "detail": f"Re-categorization failed: {exc}"},
            status_code=500,
        )

    # Update each job in the database
    updated = 0
    for job in recategorized:
        try:
            upsert_job(user_id, job)
            updated += 1
        except Exception as exc:
            log.error("Failed to update job %s: %s", job.get("id"), exc)

    log.info("Re-scored %d jobs for user %s", updated, user_id)

    return JSONResponse({
        "status": "ok",
        "message": f"Re-categorized {updated} jobs",
        "updated": updated,
    })


# ══════════════════════════════════════════════════════════════════════
#  HEALTH CHECK
# ══════════════════════════════════════════════════════════════════════
@app.get("/health")
async def health():
    """Health check with scraper auto-detection status."""
    scraper_info = get_scraper_status()

    return JSONResponse({
        "status": "healthy",
        "app": settings.app.title,
        "scraper_mode": scraper_info["mode"],
        "scrapers_resolved": scraper_info["resolved"],
        "scraper_details": scraper_info["scrapers"],
    })


# ══════════════════════════════════════════════════════════════════════
#  CATCH-ALL 404 HANDLER
# ══════════════════════════════════════════════════════════════════════
@app.exception_handler(404)
async def not_found_handler(request: Request, exc):
    """Render a friendly 404 page using the base template."""
    user = _get_current_user(request)
    # Return JSON for API routes, HTML for browser routes
    if request.url.path.startswith("/api/"):
        return JSONResponse(
            {"status": "error", "detail": "Endpoint not found"},
            status_code=404,
        )
    return templates.TemplateResponse(
        "base.html",
        {
            "request": request,
            "user": user,
            "flash_msg": "Page not found.",
            "flash_type": "warning",
        },
        status_code=404,
    )


# ══════════════════════════════════════════════════════════════════════
#  GENERIC ERROR HANDLER
# ══════════════════════════════════════════════════════════════════════
@app.exception_handler(500)
async def server_error_handler(request: Request, exc):
    """Handle unexpected server errors gracefully."""
    log.error("Unhandled server error on %s: %s", request.url.path, exc)
    user = _get_current_user(request)
    if request.url.path.startswith("/api/"):
        return JSONResponse(
            {"status": "error", "detail": "Internal server error"},
            status_code=500,
        )
    return templates.TemplateResponse(
        "base.html",
        {
            "request": request,
            "user": user,
            "flash_msg": "An unexpected error occurred. Please try again.",
            "flash_type": "danger",
        },
        status_code=500,
    )


# ══════════════════════════════════════════════════════════════════════
#  DEBUG ENDPOINTS
# ══════════════════════════════════════════════════════════════════════
@app.get("/debug/pipeline", response_class=HTMLResponse)
async def debug_pipeline(request: Request):
    """Temporary debug endpoint to diagnose empty results."""
    user = _get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    user_id = user["id"]
    output = []

    # 1. Check CV profile
    profile = get_cv_profile(user_id)
    if not profile:
        output.append("❌ No CV profile found. Upload a CV first.")
        return HTMLResponse("<br>".join(output))

    output.append(f"✅ CV profile found: {profile['filename']}")

    # 2. Check parsed data
    try:
        parsed = json.loads(profile["parsed_json"])
        skills = parsed.get("skills", [])
        keywords = parsed.get("keywords", [])
        summary = parsed.get("summary", "")
        output.append(f"✅ Parsed: {len(skills)} skills, {len(keywords)} keywords")
        output.append(f"   Skills: {skills[:10]}")
        output.append(f"   Keywords: {keywords[:10]}")
        if not skills and not keywords:
            output.append("⚠️ No skills or keywords extracted — matching will be weak")
    except Exception as exc:
        output.append(f"❌ Failed to parse CV JSON: {exc}")

    # 3. Check embedding
    try:
        embedding = json.loads(profile["embedding_json"])
        output.append(f"✅ Embedding: {len(embedding)} dimensions")
        if not embedding:
            output.append("❌ Embedding is empty — all scores will be zero")
        elif all(v == 0 for v in embedding):
            output.append("❌ Embedding is all zeros — all scores will be zero")
    except Exception as exc:
        output.append(f"❌ Failed to parse embedding: {exc}")

    # 4. Check search sessions
    session = get_latest_session(user_id)
    if not session:
        output.append("⚠️ No search session found. Run a search first.")
    else:
        output.append(f"✅ Latest session: status={session['status']} "
                      f"total_found={session['total_found']} "
                      f"keywords='{session['query_keywords']}'")
        if session["status"] == "error":
            output.append("❌ Search session ended with error — check logs")
        if session["status"] == "pending":
            output.append("⚠️ Search session still pending — worker may not have started")

    # 5. Check stored jobs
    all_jobs = get_jobs_for_user(user_id, min_score=0.0, limit=9999)
    output.append(f"✅ Jobs in database: {len(all_jobs)}")

    if all_jobs:
        scores = [j["match_score"] for j in all_jobs]
        output.append(f"   Score range: {min(scores):.4f} - {max(scores):.4f}")
        output.append(f"   Mean score: {sum(scores)/len(scores):.4f}")

        cats = {}
        for j in all_jobs:
            c = j.get("category", "Unknown")
            cats[c] = cats.get(c, 0) + 1
        output.append(f"   Categories: {cats}")

        # Show top 3
        output.append("   Top 3 jobs:")
        for j in all_jobs[:3]:
            output.append(
                f"     - [{j['category']}] {j['title']} @ {j['company']} "
                f"(match={j['match_score']:.4f} sem={j['semantic_score']:.4f} "
                f"kw={j['keyword_score']:.4f})"
            )
    else:
        output.append("❌ No jobs stored — either scrapers returned nothing or scoring failed")

    # 6. Check threshold
    from utils.db import get_reinforcement_threshold
    threshold = get_reinforcement_threshold(user_id)
    base_threshold = settings.matching.similarity_threshold
    output.append(f"✅ Base threshold: {base_threshold}")
    output.append(f"   Reinforcement threshold: {threshold}")
    if threshold and threshold > 0.8:
        output.append("⚠️ Threshold is very high — may be filtering out all results")

    # 7. Test scraper directly
    output.append("")
    output.append("── Live Scraper Test ──")
    try:
        from scrapers import SCRAPER_REGISTRY
        active = settings.active_scrapers
        output.append(f"Active scrapers: {active}")

        for name in active:
            cls = SCRAPER_REGISTRY.get(name)
            if cls:
                output.append(f"   {name}: class={cls.__name__} ✅")
            else:
                output.append(f"   {name}: NOT FOUND ❌")
    except Exception as exc:
        output.append(f"❌ Scraper registry error: {exc}")

    # 8. Check config
    output.append("")
    output.append("── Config ──")
    output.append(f"Semantic weight: {settings.matching.semantic_weight}")
    output.append(f"Keyword weight: {settings.matching.keyword_weight}")
    output.append(f"Fit threshold: {settings.matching.categories.fit_threshold}")
    output.append(f"Stretch threshold: {settings.matching.categories.stretch_threshold}")
    output.append(f"Max results per source: {settings.scrapers.max_results_per_source}")
    output.append(f"OpenAI key set: {'Yes' if settings.openai_api_key else 'No'}")

    html = "<html><body style='font-family:monospace;padding:20px;'>"
    html += "<h2>Pipeline Debug</h2>"
    html += "<pre>" + "\n".join(output) + "</pre>"
    html += "<br><a href='/dashboard'>Back to Dashboard</a>"
    html += "</body></html>"
    return HTMLResponse(html)


@app.get("/debug/scrapers")
async def debug_scrapers(request: Request):
    """Test each resolved scraper with detailed diagnostics."""
    user = _get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    import traceback

    # Get full scraper status
    status_info = get_scraper_status()
    resolved = status_info["resolved"]
    mode = status_info["mode"]

    results = {
        "_mode": mode,
        "_resolved": resolved,
        "_all_scrapers": [],
    }

    # Show status of every registered scraper
    for s in status_info["scrapers"]:
        results["_all_scrapers"].append({
            "name": s["name"],
            "class": s["class"],
            "source": s["source"],
            "is_demo": s["is_demo"],
            "is_active": s["is_active"],
            "has_valid_keys": s["has_valid_keys"],
            "missing_keys": s["key_details"]["missing"],
            "placeholder_keys": s["key_details"]["placeholder"],
            "fallback": s["fallback"],
        })

    # Test each resolved scraper with a live search
    for name in resolved:
        cls = SCRAPER_REGISTRY.get(name)
        if not cls:
            results[name] = {
                "status": "ERROR",
                "error": f"Scraper '{name}' not found in SCRAPER_REGISTRY",
            }
            continue

        try:
            scraper = cls()
            scraper.clear_cache()

            log.info("Debug: testing scraper '%s' (%s)", name, cls.__name__)

            jobs = await scraper.search(
                keywords=["Python", "Developer"],
                location="Remote",
                max_results=3,
            )

            if jobs:
                sample = dict(jobs[0])
                if len(sample.get("description", "")) > 200:
                    sample["description"] = sample["description"][:200] + "..."

                results[name] = {
                    "status": "OK",
                    "scraper_class": cls.__name__,
                    "source_name": scraper.source_name,
                    "is_demo": name in ("indeed", "linkedin"),
                    "count": len(jobs),
                    "sample_job": sample,
                    "all_titles": [j.get("title", "") for j in jobs],
                }
            else:
                results[name] = {
                    "status": "EMPTY",
                    "scraper_class": cls.__name__,
                    "source_name": scraper.source_name,
                    "is_demo": name in ("indeed", "linkedin"),
                    "count": 0,
                    "message": "Scraper returned zero results",
                    "suggestion": (
                        "If this is an API scraper, check your API key. "
                        "Set mode to 'auto' in config.yaml to fall back to demo automatically."
                    ),
                }

        except Exception as exc:
            results[name] = {
                "status": "ERROR",
                "scraper_class": cls.__name__,
                "error_type": type(exc).__name__,
                "error_message": str(exc),
                "traceback": traceback.format_exc(),
                "suggestion": (
                    "Check data/logs/app.log for details. "
                    "If API-related, verify your keys in .env"
                ),
            }

    # Also test any inactive demo scrapers as available fallbacks
    demo_scrapers = {"indeed", "linkedin"}
    inactive_demos = demo_scrapers - set(resolved)

    if inactive_demos:
        results["_available_fallbacks"] = {}
        for demo_name in sorted(inactive_demos):
            cls = SCRAPER_REGISTRY.get(demo_name)
            if not cls:
                continue
            try:
                scraper = cls()
                scraper.clear_cache()
                jobs = await scraper.search(["Python", "Developer"], "Remote", 3)
                results["_available_fallbacks"][demo_name] = {
                    "status": "OK" if jobs else "EMPTY",
                    "count": len(jobs),
                    "message": (
                        f"Demo scraper '{demo_name}' is available as fallback. "
                        f"Set mode to 'auto' in config.yaml to use it automatically."
                    ),
                }
            except Exception as exc:
                results["_available_fallbacks"][demo_name] = {
                    "status": "ERROR",
                    "error": str(exc),
                }

    # Add configuration summary
    results["_config_summary"] = {
        "mode": mode,
        "config_active_list": settings.active_scrapers,
        "resolved_active_list": resolved,
        "max_results_per_source": settings.scrapers.max_results_per_source,
        "similarity_threshold": settings.matching.similarity_threshold,
        "api_keys": {
            "openai": "set" if (settings.openai_api_key and
                               not settings.openai_api_key.startswith("your-")) else "missing",
            "rapidapi": "set" if (getattr(settings, "rapidapi_key", "") and
                                 not getattr(settings, "rapidapi_key", "").startswith("your-")) else "missing",
            "serpapi": "set" if (getattr(settings, "serpapi_key", "") and
                               not getattr(settings, "serpapi_key", "").startswith("your-")) else "missing",
            "linkedin_client_id": "set" if (getattr(settings, "linkedin_client_id", "") and
                                           not getattr(settings, "linkedin_client_id", "").startswith("your-")) else "missing",
            "linkedin_client_secret": "set" if (getattr(settings, "linkedin_client_secret", "") and
                                               not getattr(settings, "linkedin_client_secret", "").startswith("your-")) else "missing",
        },
        "how_to_switch_modes": {
            "auto": "Set scrapers.mode to 'auto' in config.yaml — best scraper per source auto-selected",
            "manual": "Set scrapers.mode to 'manual' in config.yaml — uses exactly scrapers.active list",
        },
    }

    return JSONResponse(results, status_code=200)


# ══════════════════════════════════════════════════════════════════════
#  ENTRY POINT
# ══════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import uvicorn

    log.info(
        "Starting server on %s:%s (debug=%s)",
        settings.app.host,
        settings.app.port,
        settings.app.debug,
    )

    uvicorn.run(
        "app:app",
        host=settings.app.host,
        port=settings.app.port,
        reload=settings.app.debug,
    )
