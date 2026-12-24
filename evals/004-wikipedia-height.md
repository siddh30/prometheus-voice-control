# Wikipedia — search and extract a fact.

- category: wikipedia
- intent: Go to wikipedia.org and find out how tall Mount Everest is. Tell me the height in one sentence.
- host: wikipedia.org
- expect: 8,84
- max_steps: 6
- timeout: 180
- fake_site: false

## Why this case exists

Real-site read-only eval. Proves the agent can search, navigate, and extract a
specific fact from an unfamiliar page. Expected: "8,848" or "8848" metres.