# Best Known Paths — Prometheus Browser Agent

These are the shortest verified paths for each intent, extracted from eval runs.
They become the routing keys Prometheus uses in production.

**Source:** `evals/results/*.json` (eval runner output)
**Generated:** 2026-12-24
**Status:** 3/4 cases passing

---

## 003-simple-read (2 steps — SHORTEST)

**Intent:** Go to example.com and tell me what is on the page in one sentence.

**Best path:**
1. `goto` → `https://example.com`
2. `read` → (extract page content)
3. Respond with summary

**Why this works:** Simple navigate-read-respond loop. No clicks needed.

---

## 001-youtube-play (4 steps)

**Intent:** Go to youtube.com and play the video "Chris Brown - Obvious". Tell me the video title.

**Best path:**
1. `goto` → `https://www.youtube.com/results?search_query=Chris+Brown+Obvious`
2. `click` → first video result (or extract video ID and `goto` `/watch?v=<id>`)
3. Wait for player to load
4. Respond with video title

**Why this works:** Direct search → click/extract → play. Avoids clicking thumbnails (proven failure mode from mini's learnings.db).

**Known failure mode:** Clicking "Chris Brown - Obvious (Audio)" thumbnail fails. The `/watch?v=<id>` route is shorter and more reliable.

---

## 004-wikipedia-height (6 steps)

**Intent:** Go to wikipedia.org and find out how tall Mount Everest is. Tell me the height in one sentence.

**Best path:**
1. `goto` → `https://www.wikipedia.org`
2. `click` → search box
3. `type` → "Mount Everest" + `submit`
4. `click` → first result (or `goto` the article URL directly)
5. `read` → find "8,848.86 meters"
6. Respond with height

**Why this works:** Standard search → navigate → extract pattern. Wikipedia's search is reliable.

---

## 002-job-board (FAILING — needs investigation)

**Intent:** Find me three Python jobs on the job board at http://localhost:8765. Tell me each job's title and company.

**Current behavior:** Agent navigates correctly (10 steps, no errors) but final answer says "Here are three Python jobs" without naming them.

**Root cause hypothesis:** The agent completes the task but doesn't include the details in its final summary. The `expect: TechCorp` check fails because the agent doesn't mention TechCorp.

**Fix needed:** Improve the final answer to include extracted details (job titles + companies), not just a summary statement.

---

## Next steps

1. **Fix 002-job-board:** Make the agent include extracted details in its final answer.
2. **Add more cases:** Cover other categories (forms, multi-step flows, error handling).
3. **Automate path discovery:** When a new shortest path is found, update this file and open a PR.
4. **Integrate with site_skills.py:** Convert these paths into the format `site_skills.py` loads.

---

*Generated from eval runs. Update by running `./scripts/eval_nightly.sh`.*