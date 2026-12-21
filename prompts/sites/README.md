# Site skills

One file per website (shortcuts and quirks the browser agent should know there), or per kind of task
(`jobs.md`: what to ask before a job search). A task file has words but no domains. The agent's main instructions
(`prompts/qwen_agent_prompt.txt`) stay general and work on any site; a site's file is added only when it applies:

- when the request names the site (any word in `words:`), it is added to the request, and
- the first time the agent lands on one of its `domains:` in a session, it is added after that page.

Write only what has been checked on the real site: direct URLs and their parameters, where things are on the page,
what to avoid. Keep each file short (it costs model time on every request that uses it). Loaded by
`src/voicectl/agents/site_skills.py`.
