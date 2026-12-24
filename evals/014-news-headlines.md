# News headlines — read today's top stories.

- category: general
- intent: Go to the BBC News website and tell me the top 3 headlines right now.
- host: bbc.com
- expect: BBC
- max_steps: 8
- timeout: 240
- fake_site: false

## Why this case exists

Reading a news homepage is a pure read-and-summarize task: no search box,
no login, just scan the top of a content-rich page and report. Tests
whether the agent can pick the "top" items out of a dense page without
opening every article.