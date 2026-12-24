# Weather check — read current conditions for a city.

- category: general
- intent: Check the weather in San Francisco. Tell me the current temperature and the conditions.
- host: weather.com
- expect: Francisco
- max_steps: 8
- timeout: 240
- fake_site: false

## Why this case exists

A simple, high-frequency real task: navigate to a weather site, read the
current conditions block, and report temperature + conditions. No login,
no bot wall — a good baseline for "everyday browser use".