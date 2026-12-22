# MacBook Air: what changed, and what to clean up there

For the session or person working on the MacBook Air. The Mac mini is the main machine (stable app, release snapshots,
the code was changed there). The Air has its own copy of the repo, its own app and its own SSH setup. Read this after
`git pull`. No usernames, addresses or keys are in this file (the repo is public).

## 1. Code changes made on the Mac mini (2026-12-20)
| Change | File | Why |
|---|---|---|
| Build with Xcode's Swift, not whatever `swift` is first on PATH | `scripts/build_app.sh` | A swiftly toolchain on PATH was older than Xcode's SDK and could not read it (errors about an unknown target argument and a missing Combine module). The script now always uses Xcode's own Swift. **The Air may have the same swiftly setup.** |
| Stop rejecting transcripts that contain `.com` or `www.` | `src/voicectl/stt/openai_api.py` (`HALLUCINATIONS`) | "order me a pizza on google.com" was heard correctly by Whisper, then dropped as a hallucination, so the voice loop did nothing after "transcribing". Subtitle phrases and a lone "you" are still dropped. |
| Docs regrouped into folders, paths rewritten | `docs/` | See `docs/README.md`. `DESIGN.md`, `INSTALLATION.md` and `docs/domain-knowledge/` did not move (code and tests read them). |
| Ignore `*.bak` and `scripts/spark-launcher/` | `.gitignore` | `deploy.sh` leaves `config.yaml.bak`; the launcher lives in its own private repo. |
| New context docs and `scripts/export_context.sh` | `docs/context/`, `docs/hermes/HERMES_HANDOFF.md` | Hand-off material for Hermes and for this machine. |

**`config.yaml` is the same on every Mac and is committed** (`agent.backend: adk`, `browser.backend: chrome` = your real Chrome, no prompts).
`deploy.sh` no longer rewrites it. If the Air has local edits from an older `deploy.sh`, run `git checkout config.yaml` before
`git pull`.

## 2. Outside the repo (the Air needs these too)
- **Spark Launcher** now lives in its own private repo, `siddh30/spark-launcher` (the script, an SSH config sample and a README
  with install and update steps). The Air should clone it and rebuild the launcher app from it.
- **SSH config:** the `spark` entry picks the LAN name at home and the Tailscale name away, and both names share one host
  key. The Air's own key must be authorized on the Spark once, at home. Never copy private keys between Macs.
- **Tailscale** must be signed in with the same account for the away path. The Air is already on the tailnet.

## 3. Clean-up to do on the Air
1. Park any local edits, confirm the branch is `single-mode`, then pull with rebase.
2. Check which Swift is first on PATH. If it is a swiftly toolchain, that is fine now, but never run a manual Swift build in
   `overlay/` with it.
3. Delete the old overlay build output so the next build starts clean.
4. Look for duplicate or stale copies of Spark Launcher and Voice Control anywhere on the disk. Keep one of each in
   `~/Applications` and delete the rest. A stale copy is why the launcher looked different from the mini's.
5. Rebuild the launcher from the private repo and check that its script is identical to the mini's.
6. Trust the local signing certificate (one password prompt), then rebuild the app or cut a release with `scripts/deploy.sh`.
7. Remove leftovers: `config.yaml.bak`, scratch copies of the launcher script and SSH config in the home folder, and old
   release snapshots beyond the last five.
8. Re-grant macOS permissions if asked (Microphone, Accessibility, Input Monitoring, Screen Recording).

## 4. How to tell it worked
- The git log shows the build-script and speech-to-text commits.
- SSH to the Spark works the same at home and on a phone hotspot.
- The model server health check through the tunnel answers 200.
- The tests pass.
- Saying "order me a pizza on google.com" no longer logs `whisper returned nothing usable`.

## 5. Known open problem (do not fix it on the Air)
After the transcript is accepted, the browser plan fails at step 1 because the planner's "expected text" is a description,
not text on the page. That is agent logic and belongs to Hermes: see `docs/hermes/HERMES_HANDOFF.md`.

## 6. Done on the Air (2026-12-20)
- Branch `single-mode`, pulled. Swift: Xcode 26.6 with `/usr/bin/swift` 6.3.3, no swiftly installed, so no toolchain
  mismatch. Old `overlay/.build` deleted; the overlay builds clean.
- Spark Launcher: one copy, in `~/Applications`; its script matches the private repo (same md5 once the trailing blank
  line is ignored). A duplicate in `/Applications` was moved to the Trash. That copy matched too, so "looks different" was not
  the script.
- Removed (to the Trash): Prometheus Swarm, Prometheus TV and Prometheus Switch apps, their data folders and the swarm
  worker LaunchAgent; Gstrl and Gstrl Object Trainer. Only Voice Control (single mode) is left.
- New `scripts/spark_tunnel.sh` (installed as LaunchAgent `com.voicectl.spark-tunnel`): keeps `localhost:8000` forwarded
  to the Spark, LAN at home and Tailscale away, and reconnects when the network changes. `deploy.sh` now installs it
  instead of starting a one-off tunnel. vLLM binds `127.0.0.1:8000` on the Spark, so a tunnel is required.
- Python: the dev `.venv` was 3.15 (no `onnxruntime` wheel) while `release.sh` builds on 3.14. Added `.python-version`
  (3.14) and rebuilt `.venv`. `tests/` pass (362); the `test_maintenance` timing failure that blocked `deploy.sh` is fixed
  (see `MAC_MINI.md` section 3).
- Agent mode did nothing on the Air while it opened Google on the mini. Cause: Playwright's Chromium was never downloaded
  on the Air (`~/Library/Caches/ms-playwright` missing), so the first browser step failed and the turn ended with an
  empty answer and no error shown. Installed it with the release's own Playwright (1.63.0); `deploy.sh` now does this
  after every release.

**Still to do on the Air:** the signing certificate "Voice Control Local Signing" does not exist yet (run
`scripts/setup_signing.sh`, one password prompt), and the live app still runs the 2026-11-01 release from the old branch,
so none of the single-mode code is live until `scripts/deploy.sh` runs.
