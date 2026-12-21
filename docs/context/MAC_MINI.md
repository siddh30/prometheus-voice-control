# Mac mini: what changed on the Air (2026-12-20), and what to do on the mini

For the session or person working on the Mac mini. Written on the MacBook Air after it was brought up to date with
`single-mode`. No usernames, addresses or keys are in this file (the repo is public). The Air's own record is
`docs/context/MACBOOK_AIR.md` section 6.

## 1. What changed in the repo
| Change | File | Why |
|---|---|---|
| Background tunnel to the Spark that picks the route by network | `scripts/spark_tunnel.sh` (new) | vLLM on the Spark binds `127.0.0.1:8000` only, so the Mac must tunnel. A one-off `ssh -N -L` tunnel dies when the Mac changes networks and, if opened over Tailscale, stays on Tailscale after you get home. The new script runs as LaunchAgent `com.voicectl.spark-tunnel` and asks `ssh -G spark` for the route every 20 s. The `spark` entry's `Match` rules give the LAN name at home and the Tailscale name away. If the route changed or the tunnel died, it reconnects. The app keeps calling `http://localhost:8000/v1`. |
| `deploy.sh` installs that tunnel | `scripts/deploy.sh` (`ensure_model`) | Replaces the `nohup ssh -N -L 8000...` one-off tunnel. |
| Python pinned to 3.14 | `.python-version` (new) | `release.sh` builds releases on 3.14, but `uv` made the Air's dev `.venv` on 3.15, where `onnxruntime` has no wheel. Now dev and releases use the same Python. |
| Docs: tunnel steps, "vLLM binds 0.0.0.0" corrected | `docs/INSTALLATION.md`, `docs/design/LOCAL_MODEL_PLAN.md`, `docs/design/LLM_CONNECTION_ARCHITECTURE.md`, `scripts/install_deps.sh` | The old text suggested calling the Spark's LAN address directly; that never worked. |

Measured on the Air on the home Wi-Fi: LAN and Tailscale routes take the same time (~28 ms health check, ~110 ms for a
5-token chat). Tailscale already goes direct over the LAN at home, so the LAN route is preferred for simplicity, not speed.

## 2. To do on the mini
1. `git pull --rebase` on `single-mode`.
2. **Replace the manual tunnel.** Stop any `ssh -N ... -L 8000...` started by hand or by an older `deploy.sh` (only that
   one, by its pid: `lsof -nP -iTCP:8000 -sTCP:LISTEN`). Then run `scripts/spark_tunnel.sh install`. Check it with
   `scripts/spark_tunnel.sh status` (it should show the LAN name and `model: answers`).
   - The script installs a copy at `~/Library/Application Support/VoiceControl/spark_tunnel.sh`, because launchd may not
     read files under `~/Desktop` or `~/Documents`. Re-run `install` after changing the script.
   - The mini's `~/.ssh/config` must have the same `Match` rules for `spark` as the Air (sample in the private
     spark-launcher repo). Without them the tunnel always uses whatever `HostName` the `spark` entry has.
3. **Python:** `.venv/bin/python -V`. If it is not 3.14, run `uv sync --python 3.14`, then `scripts/dev.sh test`.
4. **Only single mode exists now.** If the mini still has Prometheus Swarm, Prometheus TV or Prometheus Switch, or
   Gstrl / Gstrl Object Trainer, remove them like on the Air. Unload `com.siddharth.prometheusswarm.worker` first
   (`launchctl bootout gui/$(id -u)/com.siddharth.prometheusswarm.worker`). Then move the apps, their
   `~/Library/Application Support/{PrometheusSwarm,PrometheusTV,Gstrl}` folders and that LaunchAgent plist to the Trash.
   Keep Voice Control, Spark Launcher and Hermes.app. Ask the user before trashing anything.
5. `deploy.sh` now runs `playwright install chromium` with the release's Python after each release (a no-op when the
   mini already has it). The Air was missing it, which is why agent mode opened Google on the mini but not on the Air.
6. Next deploy (`scripts/deploy.sh`) will find the tunnel already listening and leave it alone.

## 3. Test state
`tests/` (what `deploy.sh` runs): 362 passed, 6 skipped, three runs in a row on the Air.
`test_voice_command_runs_the_cleanup` used to fail and block `deploy.sh`: its setup kept the real memory extractor (a live
Haiku call), and the test waited only 0.3 s. The setup now passes a fake extractor. The real path was checked separately against
the live model: "clean your memory" took 1.2 s and closed the session, so the feature itself works.
`scripts/dev.sh test` (no path) also collects `scripts/test_spark_infrastructure.py`, which asks for a `root` fixture
that does not exist (4 errors). That is a Spark-side script, so Hermes should fix it.

## 4. Spark Launcher question (answered)
The Air's launcher script matches the private repo exactly (same md5 once the trailing blank line is ignored). A second copy
in `/Applications` also matched and was removed. So if the Air's launcher looked different from the mini's, the script
was not the cause. Check the app icon or a cached old bundle if it still differs.
