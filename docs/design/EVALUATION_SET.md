# Evaluation Set for Prometheus Browser Agent

**Purpose:** Measure whether Qwen4-35B-A3B is ready to replace Claude for browser automation.

**Design doc rule:** Run headless Chromium on Spark with a fresh profile and no logins, against public pages or a small local fake site. Nothing real can be sent.

**Metrics recorded per task:**
- `success` — did the task complete? (binary)
- `steps` — browser tool calls made
- `model_calls` — LLM calls made
- `time_s` — wall-clock seconds
- `slot` — which slot handled it (fast vs planner)

---

## Task Categories (25 tasks)

### A. Public Page Reading (5 tasks)
These test basic navigation + content extraction on public sites.

| # | Task | Success Criteria | Expected Steps |
|---|------|------------------|----------------|
| 1 | "Go to example.com and tell me the page title" | Title contains "Example Domain" | 1-2 |
| 2 | "Go to news.ycombinator.com and list the first 5 story titles" | 5 titles extracted from front page | 2-3 |
| 3 | "Go to python.org and find the current Python version number" | Version number extracted (e.g., "3.13.x") | 2-3 |
| 4 | "Go to httpbin.org/forms/post and describe the form fields" | Lists all form field names | 2-3 |
| 5 | "Go to wikipedia.org/wiki/Special:Random and tell me what the page is about" | Summary of random Wikipedia article | 2-3 |

### B. Search Tasks (5 tasks)
These test search interaction on public sites.

| # | Task | Success Criteria | Expected Steps |
|---|------|------------------|----------------|
| 6 | "Search DuckDuckGo for 'Qwen4 language model' and tell me the first result title" | First result title extracted | 2-3 |
| 7 | "Search YouTube for 'python tutorial' and tell me the first video title" | First video title extracted | 2-3 |
| 8 | "Go to GitHub and search for 'browser automation' repositories, tell me the first repo name" | First repo name extracted | 3-4 |
| 9 | "Search Google for 'site:arxiv.org transformer attention' and tell me the first paper title" | First paper title extracted (or Google blocks — note it) | 3-4 |
| 10 | "Go to Stack Overflow and find the top question tagged 'python'" | Top question title + vote count | 3-4 |

### C. Form Filling (4 tasks)
These test typing + form submission on public test forms.

| # | Task | Success Criteria | Expected Steps |
|---|------|------------------|----------------|
| 11 | "Go to httpbin.org/forms/post, fill in name='Test User', comment='Hello', and submit" | POST response shows filled form data | 3-4 |
| 12 | "Go to the-internet.herokuapp.com/login, log in with tomsomerville/SuperSecretPassword!, tell me the success message" | Success message extracted | 4-5 |
| 13 | "Go to the-internet.herokuapp.com/login, try wrong password wrong123, tell me the error message" | Error message extracted | 4-5 |
| 14 | "Go to httpbin.org/forms/post, fill in all fields with valid data, submit, and verify the response" | Response contains all filled values | 4-5 |

### D. Job Search Simulation (5 tasks)
These run against the **local fake site** (job-listing-style pages). No real LinkedIn.

| # | Task | Success Criteria | Expected Steps |
|---|------|------------------|----------------|
| 15 | "Go to the local job site and find all Python job listings" | All Python jobs listed with title + company | 2-3 |
| 16 | "On the local job site, filter jobs by location 'Remote' and list them" | Only remote jobs listed | 3-4 |
| 17 | "On the local job site, find the highest-paying Python job" | Highest salary job extracted | 3-4 |
| 18 | "On the local job site, compare the first 3 job listings" | 3 jobs compared by salary + requirements | 4-5 |
| 19 | "On the local job site, find jobs that mention 'ADK' or 'Google'" | ADK/Google jobs listed | 3-4 |

### E. Multi-Step / Follow-Up (3 tasks)
These test planning + execution over multiple steps.

| # | Task | Success Criteria | Expected Steps |
|---|------|------------------|----------------|
| 20 | "Go to example.com, then go to iana.org, then go back to example.com. Tell me the title of each page in order." | 3 titles in order: Example Domain → IANA → Example Domain | 4-5 |
| 21 | "Go to the local job site, find all Remote Python jobs, then for each one tell me the company name and salary." | Each job: company + salary extracted | 5-7 |
| 22 | "Search for 'AI agent' on DuckDuckGo, open the first result, and summarize what it's about in 2 sentences." | 2-sentence summary of first result page | 4-6 |

### F. Edge Cases / Error Handling (3 tasks)
These test fallback behavior and error handling.

| # | Task | Success Criteria | Expected Steps |
|---|------|------------------|----------------|
| 23 | "Go to a page that doesn't exist (example.com/nonexistent) and tell me what happened" | Agent reports 404 or error clearly | 2-3 |
| 24 | "Go to a page with very little text (example.com) and try to read it. If text fails, take a screenshot." | Agent falls back to screenshot or reports text too short | 3-4 |
| 25 | "Go to a page that requires JavaScript (e.g., a React app) and tell me what you see" | Agent reports what it can/can't see | 2-4 |

---

## Execution Plan

### Where to Run
- **Spark:** Headless Chromium (Playwright), fresh profile, no logins. All public pages + local fake site. Nothing real gets sent.
- **Mac:** Only if needed for real-Chrome testing (not needed for eval set).

### How to Run
1. Start local fake site (if using the job-listing simulation):
   ```bash
   cd /home/siddharth/projects/mini/prometheus-voice-control
   uv run python scripts/serve_fake_site.py &
   ```
2. Run eval set:
   ```bash
   uv run python scripts/run_eval.py --model Qwen4-35B-A3B --output eval_results.json
   ```
3. Compare with Claude (if available):
   ```bash
   uv run python scripts/run_eval.py --model claude-sonnet-4 --output eval_results_claude.json
   ```

### Success Gate
- **Qwen ready for production** if: ≥80% success rate on categories A-D (public pages + forms), ≥60% on E-F (multi-step + edge cases).
- **Not ready** if: <60% on A-D, or any category has <50%.

---

## Next Steps
1. Build local fake site (job-listing pages) → `scripts/serve_fake_site.py`
2. Build eval runner → `scripts/run_eval.py`
3. Run on Qwen → record results
4. Run on Claude (if available) → compare
5. Decide: ready for production or not?