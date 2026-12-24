# Job search — find jobs and report details.

- category: fake_site
- intent: Find me three Python jobs on the job board at http://localhost:8765. Tell me each job's title and company.
- host: local
- expect: engineer
- max_steps: 8
- timeout: 180
- fake_site: true

## Why this case exists

The fake job board (scripts/serve_fake_site.py) is the deterministic test surface.
This proves the agent can navigate a list, open items, and extract structured data.
Expected: at least one of the three jobs is "Senior Python Engineer" at TechCorp.