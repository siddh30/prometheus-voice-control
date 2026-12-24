# Dinner party — plan a menu for friends.

- category: recipes
- intent: Plan a dinner party for 6 friends. Find one pasta recipe and one dessert recipe online. Tell me the names of both recipes and the total prep plus cook time.
- host: allrecipes.com
- expect: pasta
- max_steps: 12
- timeout: 360
- fake_site: false

## Why this case exists

A multi-goal planning task: two separate searches, two page reads, and a
combined answer. Tests whether the agent can hold two sub-goals and merge
results without losing track of the first one.