# Pizza recipe — search and read a recipe page.

- category: recipes
- intent: Find a pizza recipe on allrecipes.com. Tell me the recipe name and how many ingredients it needs.
- host: allrecipes.com
- expect: pizza
- max_steps: 8
- timeout: 240
- fake_site: false

## Why this case exists

Recipe search is a clean navigate → search → read loop on a content-rich
site with no login wall. Proves the agent can extract structured info
(recipe name, ingredient count) from an article page.