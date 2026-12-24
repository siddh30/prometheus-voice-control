# YouTube — play a specific video.

- category: youtube
- intent: Go to youtube.com and play the video "Chris Brown - Obvious". Tell me the video title.
- host: youtube.com
- expect: obvious
- max_steps: 6
- timeout: 180
- fake_site: false

## Why this case exists

From mini's learnings.db (#4, #5):
> On youtube.com, going straight to /watch works every time; skip clicking through.
> On youtube.com: mouse-clicking 'Chris Brown - Obvious (Audio) first result thumbnail' failed,
> but opening '/watch' worked.

The shortest known path is: search → open `/watch?v=<id>` directly. Clicking thumbnails fails.
This eval proves the agent can find the video and reach a playable state.