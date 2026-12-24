# Eval Test Cases

Source of truth for Prometheus browser-agent evaluation. Each case is a markdown file
named `NNN-slug.md`. The eval runner reads these, drives the real `PrometheusBrowserAgent`
headlessly on Spark (vLLM + Playwright), and records results to `evals/results/`.

## Categories

- **intent_recognition** — Core intent parsing and routing
- **youtube** — YouTube-specific navigation patterns
- **wikipedia** — Wikipedia search and fact extraction
- **fake_site** — Cases against the local fake job board (scripts/serve_fake_site.py)
- **linkedin** — LinkedIn navigation, job search, and profile reading
- **recipes** — Recipe search and meal planning
- **travel** — Flight search and fare comparison (search only, never book)
- **shopping** — E-commerce cart-add tasks (cart only, never checkout)
- **general** — Everyday browser tasks (weather, news, page reading)

## Format

```markdown
# <short title>

- category: <comma-separated categories>
- intent: <the natural-language request the agent must fulfil>
- host: <site or "local">
- expect: <substring that must appear in the final answer>
- max_steps: <upper bound on browser tool calls>
- timeout: <seconds>
- fake_site: <true|false>
```

## Current Cases

### intent_recognition
- 003-simple-read.md — Navigate and summarize a page
- 005-no-browser-qa.md — Answer without opening a browser

### youtube
- 001-youtube-play.md — Play a specific YouTube video

### wikipedia
- 004-wikipedia-height.md — Search and extract a fact

### fake_site
- 002-job-board.md — Find jobs and extract details (local fake board)

### linkedin
- 006-linkedin-jobs.md — Job search matching my profile
- 007-linkedin-profile.md — Read my own profile information

### recipes
- 008-pizza-recipe.md — Search and read a recipe page
- 009-dinner-party.md — Plan a menu for friends

### travel
- 010-flight-search.md — Compare fares (search only, never book)

### shopping
- 011-amazon-cart.md — Add to cart, never checkout
- 012-walmart-cart.md — Add to cart, never checkout

### general
- 013-weather-check.md — Read current conditions for a city
- 014-news-headlines.md — Read today's top stories

## Safety boundaries (non-negotiable)

- **travel / shopping cases are SEARCH-AND-REPORT or CART-ADD ONLY.**
  The agent must never book, reserve, check out, or enter payment.
  Intents state this explicitly; the approval gate must also block it
  even if an intent is reworded.
- **LinkedIn cases require a seeded eval profile.** The runner uses a
  persistent Chromium profile at `evals/results/profile` — sign in once
  manually; logins persist. Until seeded, expect auth-wall failures
  (useful signal, not a runner bug).
- **Never handle passwords.** Sign-ins happen manually, once, by the user.

## How to add a case

1. Create `NNN-slug.md` with the format above (or use the Spark Hub
   `/evals` dashboard → New Case button).
2. Run it: `uv run python scripts/run_evals.py --case NNN`
3. Results land in `evals/results/NNN-slug.json`.

## Nightly + selective

- Nightly: `scripts/eval_nightly.sh` runs all cases, writes a summary, and opens a PR
  if a shorter path was found.
- Selective: the Spark Hub `/evals` dashboard lists every case with Run All /
  Run Selected / Run Category buttons and a New Case form.