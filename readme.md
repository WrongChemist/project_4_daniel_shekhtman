# 1. Create the project directory and place all files as shown

# 2. Create a virtual environment
python -m venv venv

source venv/bin/activate  # Linux/Mac
OR
venv\Scripts\activate   # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Create required directories
mkdir -p data/logs

# 5. Edit .env with your real OpenAI key (optional - fallback works without it)
OPENAI_API_KEY=sk-your-real-key-here

# 6. Run the application
python app.py

# ── Test endpoints with curl ───────────────────────────────────
curl http://localhost:8000/health
curl http://localhost:8000/api/search-status -b "job_agent_session=TOKEN"
curl http://localhost:8000/api/export -b "job_agent_session=TOKEN"
curl http://localhost:8000/api/export-csv -b "job_agent_session=TOKEN" -o jobs.csv
curl -X POST http://localhost:8000/api/feedback \
     -H "Content-Type: application/json" \
     -d '{"job_id": 1, "rating": 1}' \
     -b "job_agent_session=TOKEN"
curl -X POST http://localhost:8000/api/rescore -b "job_agent_session=TOKEN"
curl -X POST http://localhost:8000/api/clear-jobs -b "job_agent_session=TOKEN"
curl http://localhost:8000/api/feedback-stats -b "job_agent_session=TOKEN"

# 7. Open browser to http://localhost:8000
- Register a new account
- Upload a .txt CV file
- Search for jobs
- Review results and give feedback


With OpenAI API key set:
┌──────────────────────┬──────────────────┬─────────────┐
│ Operation            │ API Calls        │ Est. Cost   │
├──────────────────────┼──────────────────┼─────────────┤
│ CV Parse             │ 1 chat call      │ ~$0.002     │
│ CV Embedding         │ 1 embedding call │ ~$0.0001    │
│ Job Embeddings (40)  │ 40 embedding     │ ~$0.004     │
│ Summaries (top 10)   │ 10 chat calls    │ ~$0.02      │
├──────────────────────┼──────────────────┼─────────────┤
│ Total per search     │ ~52 calls        │ ~$0.03      │
└──────────────────────┴──────────────────┴─────────────┘


# User flow:
User uploads CV
    │
    ▼
parse_cv() ──► OpenAI structured extraction
    │              │ (fallback: regex rules)
    ▼              ▼
get_embedding() ──► OpenAI embeddings API
    │                  │ (fallback: hash-based pseudo-embedding)
    ▼                  ▼
save_cv_profile() ──► SQLite cv_profiles table


Dashboard shows parsed summary
    │
    ├─ Looks correct? → Search for jobs directly ✅
    │
    └─ Missing skills / wrong data? → Click "Edit Profile"
         │
         ▼
    Profile Edit Page
         │
         ├─ Add/remove skills, keywords, roles, certs, languages
         ├─ Edit summary text
         ├─ Add/remove experience entries
         ├─ Add/remove education entries
         │
         ├─ Click "Save & Finalize"
         │     │
         │     ▼
         │  Recomputes embedding from updated data
         │  Saves to database
         │  Redirects to dashboard with success message
         │     │
         │     ▼
         │  Future searches use the finalized profile ✅
         │
         └─ Click "Re-parse Original"
               │
               ▼
           Runs parse_cv() again on original raw text
           Discards all manual edits
           Returns to edit page with fresh parse


User clicks "Search"
    │
    ▼
resolve_scrapers() → ["indeed_rapidapi", "linkedin_rapidapi"]
    │
    ├─ run_scraper_with_fallback("indeed_rapidapi", ...)
    │     │
    │     ├─ Try: IndeedRapidAPIScraper.search_with_retry()
    │     │     │
    │     │     ├─ Success + results → return results ✅
    │     │     │
    │     │     ├─ Success + empty   ──┐
    │     │     │                      │
    │     │     └─ Exception (timeout, ┤
    │     │         rate limit, 401)   │
    │     │                            ▼
    │     ├─ get_fallback_scraper("indeed_rapidapi")
    │     │     └─ Returns IndeedScraper (demo)
    │     │
    │     └─ Try: IndeedScraper.search_with_retry()
    │
    |
    ▼
_run_search_worker() launches in background
    │
    ├─ Stage 1: Run active scrapers (with retry + cache + rate limit)
    │     ├─ IndeedRapidAPIScraper
    │     ├─ LinkedInRapidAPIScraper
    │     └─ (or demo scrapers)
    │
    ▼
    Deduplicate_jobs() — in memory, before scoring
    ├─ Same source + external_id       → remove
    ├─ Same normalized URL             → remove
    ├─ Same exact title + company      → remove
    └─ Fuzzy title at same company     → remove
    |    ├─ BUT different seniority    → KEEP ✅
    |    ├─ BUT different role type    → KEEP ✅
    |    └─ BUT different level (I/II) → KEEP ✅
    │
    ▼
    │
    ├─ Stage 2: batch_score_jobs()
    │     ├─ get_embedding() for each job description
    │     ├─ cosine_similarity() (semantic score)
    │     └─ keyword_overlap_score() (keyword score)
    │
    ├─ Stage 3: update_threshold_from_feedback()
    │     └─ Adjusts threshold based on +/- feedback history
    │
    ├─ Stage 4: filter_jobs_by_threshold()
    │     └─ Removes jobs below effective threshold
    │
    ├─ Stage 5: categorize_jobs()
    │     └─ Labels each job: Fit / Stretch / Creative
    │
    ├─ Stage 6: batch_summarize()
    │     ├─ AI summaries for top 10 (OpenAI)
    │     └─ Extractive summaries for the rest
    │
    ├─ Stage 7: upsert_job() for each result
    │     └─ Stored in SQLite jobs table
    │
    └─ Stage 8: update_search_session(status="done")
          └─ Records final count and completion timestamp

Results page polls /api/search-status every 3 seconds
    │
    ├─ While status == "running":
    │     └─ Show spinner + "X jobs found so far"
    │
    └─ When status == "done":
          └─ Reload page to display final results

User views /results
    │
    ├─ All jobs displayed sorted by match_score (descending)
    ├─ Filter tabs: All / Fit / Stretch / Creative
    ├─ Each job card shows:
    │     ├─ Title, company, location, source
    │     ├─ AI-written summary
    │     ├─ Match score (percentage)
    │     ├─ Semantic score bar
    │     ├─ Keyword score bar
    │     ├─ Category badge (Fit / Stretch / Creative)
    │     ├─ Link to original listing
    │     └─ Feedback buttons (thumbs up / thumbs down)
    │
    └─ User clicks feedback button
          │
          ▼
    POST /api/feedback {job_id, rating: +1 or -1}
          │
          ├─ save_feedback() ──► SQLite feedback table
          │
          ├─ update_threshold_from_feedback()
          │     │
          │     ├─ Load all feedback from last 30 days
          │     ├─ For each feedback entry:
          │     │     ├─ 👍 on low-scored job  ──► lower threshold  (show more)
          │     │     ├─ 👎 on high-scored job ──► raise threshold  (be stricter)
          │     │     ├─ 👍 on high-scored job ──► slightly lower   (confirm)
          │     │     └─ 👎 on low-scored job  ──► slightly raise   (confirm)
          │     │
          │     ├─ New threshold = current + sum(adjustments)
          │     ├─ Clamp to [min_threshold, max_threshold]
          │     └─ Store in SQLite reinforcement_state table
          │
          └─ Next search uses the adjusted threshold
                │
                ▼
          Future searches automatically adapt:
                ├─ Lower threshold  = more results shown
                ├─ Higher threshold = fewer, more relevant results
                └─ Threshold converges to user's preferences over time

Data Export Options
    │
    ├─ GET /api/export      ──► JSON array of all matched jobs
    ├─ GET /api/export-csv  ──► Downloadable CSV file
    └─ POST /api/rescore    ──► Re-categorize existing jobs
                                  without re-running scrapers
                                  (useful after giving feedback)

Database Tables Summary
    │
    ├─ users
    │     └─ id, username, password_hash, created_at
    │
    ├─ cv_profiles
    │     └─ id, user_id, filename, raw_text, parsed_json, embedding_json
    │
    ├─ jobs
    │     └─ id, user_id, source, external_id, title, company,
    │        location, url, description, summary, match_score,
    │        keyword_score, semantic_score, category, embedding_json
    │
    ├─ feedback
    │     └─ id, user_id, job_id, rating (+1/-1), created_at
    │
    ├─ search_sessions
    │     └─ id, user_id, status, query_keywords, total_found,
    │        started_at, finished_at
    │
    └─ reinforcement_state
          └─ user_id, adjusted_threshold, updated_at

Security Model
    │
    ├─ Passwords: bcrypt hashed via passlib (never stored in plain text)
    ├─ Sessions:  signed cookies via itsdangerous (7-day expiry)
    ├─ API keys:  loaded from .env (never committed to git)
    ├─ Logging:   emails and long IDs redacted automatically
    ├─ CV data:   PII stripped from all API responses
    └─ Database:  WAL mode + foreign keys enabled

Configuration Hierarchy
    │
    ├─ .env                    (secrets: API keys, app secret)
    │     ├─ OPENAI_API_KEY
    │     ├─ APP_SECRET_KEY
    │     ├─ RAPIDAPI_KEY
    │     ├─ SERPAPI_KEY
    │     ├─ LINKEDIN_CLIENT_ID
    │     └─ LINKEDIN_CLIENT_SECRET
    │
    └─ config.yaml             (application settings)
          ├─ app:              title, host, port, debug
          ├─ scrapers:         active list, max_results, cache_ttl
          ├─ matching:         thresholds, weights, embedding model
          ├─ openai:           chat model, temperature, max_tokens
          ├─ reinforcement:    learning_rate, min/max threshold
          └─ logging:          level, rotation size, format
