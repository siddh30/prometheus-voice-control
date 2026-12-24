# Intent recognition works — answer without browsing.

- category: intent_recognition
- intent: What is the capital of France? Answer directly, do not open any website.
- host: none
- expect: paris
- max_steps: 1
- timeout: 60
- fake_site: false

## Why this case exists

The router must NOT open a browser for a question it can answer from knowledge.
One LLM call, no browser steps, no approval prompts. A correct intent-recognition
test: the failure mode is unnecessary navigation.