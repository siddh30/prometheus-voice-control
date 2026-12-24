# Intent recognition works — read the page.

- category: intent_recognition
- intent: Go to example.com and tell me what is on the page in one sentence.
- host: example.com
- expect: example
- max_steps: 4
- timeout: 120
- fake_site: false

## Why this case exists

The simplest possible eval: one goto, one read, one answer. Proves the basic
navigate-read-respond loop works. A simple action must NOT produce a note.