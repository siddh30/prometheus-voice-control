# LinkedIn job search — find jobs matching my profile.

- category: linkedin
- intent: Go to LinkedIn and search for software engineer jobs in San Francisco. Tell me the titles and companies of the first 5 job postings you see.
- host: linkedin.com
- expect: engineer
- max_steps: 12
- timeout: 300
- fake_site: false

## Why this case exists

LinkedIn is the highest-value real-world browser task: search, filter, and
read structured job listings. LinkedIn shows an auth wall / bot check for
unauthenticated automated browsers — this case requires the eval profile
(evals/results/profile) to be seeded with a one-time manual sign-in. Until
then, expect an auth-wall failure, which is itself useful signal.