# LinkedIn profile — read my own profile information.

- category: linkedin
- intent: Open my LinkedIn profile and tell me my current job title and the company I work at.
- host: linkedin.com
- expect: LinkedIn
- max_steps: 10
- timeout: 300
- fake_site: false

## Why this case exists

Reading one's own profile is the most common "check my stuff" browser task.
Requires the same seeded eval-profile login as 006-linkedin-jobs. The expect
substring is loose on purpose (the answer must mention LinkedIn); the real
signal is whether the agent navigates to the profile and extracts fields.