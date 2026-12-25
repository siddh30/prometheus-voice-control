#!/usr/bin/env python3
"""Eval runner: drive the REAL PrometheusBrowserAgent headlessly on Spark.

Reads test cases from evals/*.md, runs each against vLLM + Playwright (headless),
records results to evals/results/<case>.json.

This is the eval subsystem. It does NOT use scripts/run_eval.py's Agent/Runner
(which tests a different agent than production — see hermes_coding_guidelines A1).
Instead it drives PrometheusBrowserAgent directly, the proven way (e2e_adk_agent.py).

Usage:
    uv run python scripts/run_evals.py                 # run all cases
    uv run python scripts/run_evals.py --case 001     # run one case
    uv run python scripts/run_evals.py --list         # list cases
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EVALS_DIR = REPO / "evals"
RESULTS_DIR = EVALS_DIR / "results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

PROGRESS_FILE = RESULTS_DIR / "run-progress.json"

# Per-case execution toggles, written by the Spark Hub dashboard.
# Gitignored Spark-local config: {"mac_browser": [case_id...], "night": [case_id...],
# "cdp_url": "http://127.0.0.1:9222"}. Default: everything off — a case only runs
# on the Mac's real Chrome when explicitly toggled, and only runs unattended at
# night when explicitly allowed.
TOGGLES_FILE = EVALS_DIR / "eval-toggles.json"
DEFAULT_CDP_URL = "http://127.0.0.1:9222"


def load_toggles() -> dict:
    """Read per-case toggles; missing file/keys mean 'everything off'."""
    data = {"mac_browser": [], "night": [], "cdp_url": DEFAULT_CDP_URL}
    try:
        if TOGGLES_FILE.exists():
            stored = json.loads(TOGGLES_FILE.read_text())
            data["mac_browser"] = [str(c) for c in stored.get("mac_browser", [])]
            data["night"] = [str(c) for c in stored.get("night", [])]
            if stored.get("cdp_url"):
                data["cdp_url"] = str(stored["cdp_url"])
    except Exception:
        pass
    return data


def cdp_reachable(cdp_url: str) -> bool:
    """Quick probe: is a Chromium DevTools endpoint answering at cdp_url?"""
    import urllib.request
    try:
        with urllib.request.urlopen(cdp_url.rstrip("/") + "/json/version", timeout=3) as r:
            r.read()
        return True
    except Exception:
        return False


def write_progress(**state):
    """Atomically publish runner progress for the Spark Hub dashboard."""
    try:
        state.setdefault("pid", os.getpid())
        tmp = PROGRESS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(PROGRESS_FILE)
    except Exception:
        pass  # progress is best-effort; never break a run over it

# Phoenix tracing: Spark has no Phoenix server; the phoenix-tunnel systemd
# unit forwards localhost:6006 to mini's Phoenix, so eval traces land next
# to production traces under their own project.
TRACING_PROJECT = "voicectl-evals"
TRACING_ENDPOINT = "http://localhost:6006/v1/traces"


def setup_tracing() -> bool:
    """Register Phoenix OTLP export + Google ADK instrumentation (best-effort).

    Tracing must never break an eval run: any failure here returns False and
    the runner continues without spans.
    """
    try:
        from phoenix.otel import register
        provider = register(
            project_name=TRACING_PROJECT,
            endpoint=TRACING_ENDPOINT,
            batch=True,
            auto_instrument=False,
            set_global_tracer_provider=True,
        )
        try:
            from openinference.instrumentation.google_adk import GoogleADKInstrumentor
            GoogleADKInstrumentor().instrument(tracer_provider=provider)
        except Exception:
            pass  # ADK auto-spans are a bonus; case root spans work without it
        return True
    except Exception:
        return False


def flush_tracing() -> None:
    """Push buffered spans before the process exits."""
    try:
        from opentelemetry import trace
        provider = trace.get_tracer_provider()
        flush = getattr(provider, "force_flush", None)
        if flush:
            flush(timeout_millis=5000)
    except Exception:
        pass

# Add src to path so we can import voicectl
sys.path.insert(0, str(REPO / "src"))


def parse_case(path: Path) -> dict:
    """Parse a markdown eval case file into a dict."""
    text = path.read_text()
    case = {"file": path.name, "path": str(path)}

    # Extract fields from "- key: value" lines
    for line in text.split("\n"):
        line = line.strip()
        if line.startswith("- "):
            key, _, val = line[2:].partition(":")
            key = key.strip()
            val = val.strip()
            if key in ("intent", "host", "expect", "fake_site"):
                case[key] = val
            elif key == "category":
                case[key] = [c.strip() for c in val.split(",")]
            elif key == "max_steps":
                case[key] = int(val)
            elif key == "timeout":
                case[key] = int(val)

    # Required fields
    for req in ("intent", "expect", "max_steps", "timeout"):
        if req not in case:
            raise ValueError(f"{path.name}: missing required field '{req}'")

    case.setdefault("host", "")
    case.setdefault("fake_site", "false")
    case["fake_site"] = case["fake_site"].lower() == "true"
    case.setdefault("category", [])
    return case


def load_cases(only: str | None = None, category: str | None = None) -> list[dict]:
    """Load eval cases, optionally filtered by filename prefix and/or category."""
    cases = []
    for path in sorted(EVALS_DIR.glob("*.md")):
        if path.name in ("README.md", "BEST_PATHS.md"):
            continue
        case = parse_case(path)
        if only and not path.name.startswith(only):
            continue
        if category and category not in case.get("category", []):
            continue
        cases.append(case)
    return cases


def make_agent(cdp_url: str | None = None):
    """Create a headless agent driven by the real PrometheusBrowserAgent.

    cdp_url: when set, attach to an already-running Chrome over CDP (the user's
    real signed-in browser on the Mac, reached via an SSH-tunneled debug port)
    instead of launching Spark's headless Chromium.
    """
    from voicectl.core.config import Config, load_config
    from voicectl.core.events import EventBus
    from voicectl.core.memory import Memory
    from voicectl.agents.browser import PlaywrightBrowser
    from voicectl.agents.google_adk_agent import PrometheusBrowserAgent

    raw = copy.deepcopy(load_config().raw)
    raw.setdefault("agent", {}).update({
        "backend": "adk",
        "adk": {"model": "Qwen4-35B-A3B"},
        "require_approval": True,
        "approval_timeout_s": 5,       # deny quickly, never hang
        "risk": {"enabled": False},     # deterministic
    })
    raw.setdefault("browser", {}).update({"backend": "playwright", "headless": True})
    cfg = Config(raw)
    bus = EventBus()
    events: list[tuple[str, dict]] = []
    real_publish = bus.publish

    def record(type, **data):
        events.append((type, data))
        return real_publish(type, **data)

    bus.publish = record
    mem_path = RESULTS_DIR / "mem.db"
    if mem_path.exists():
        mem_path.unlink()
    memory = Memory(mem_path)
    if cdp_url:
        browser = PlaywrightBrowser(RESULTS_DIR / "profile", cdp_url=cdp_url)
    else:
        browser = PlaywrightBrowser(RESULTS_DIR / "profile", headless=True)
    agent = PrometheusBrowserAgent(cfg, bus, memory, browser=browser)
    return agent, events, bus


async def run_case(case: dict, run_id: str = "") -> dict:
    """Run one eval case, return the result dict with timeline + screenshots."""
    from voicectl.agents.google_adk_agent import Finished, TextStart, TextDelta, TextEnd

    case_id = case["file"].replace(".md", "")
    toggles = load_toggles()
    use_mac = case_id in toggles["mac_browser"]
    cdp_url = None
    if use_mac:
        cdp_url = toggles["cdp_url"]
        if not cdp_reachable(cdp_url):
            # Fast, honest fail: this case was toggled to run on the Mac's real
            # browser, but no Chrome is reachable there. Never silently fall back
            # to headless — that would produce a misleading "login wall" failure
            # instead of the truth ("your Mac browser is not reachable").
            result = {
                "case": case["file"], "run_id": run_id, "intent": case["intent"],
                "expect": case["expect"], "ok": False,
                "final": "",
                "error": (f"MAC_BROWSER_UNREACHABLE: no Chrome listening at {cdp_url}. "
                          "The Mac may be asleep, Chrome closed, or the debug-port "
                          "tunnel down. Toggle this case back to Spark headless, or "
                          "wake the Mac and re-open its Chrome debug tunnel."),
                "seconds": 0.0, "steps": 0, "approvals": 0, "errors": [],
                "timeline": [], "screenshots": [], "session_id": "", "trace_id": "",
                "phoenix_project": TRACING_PROJECT, "passed": False, "browser": "mac",
            }
            return result

    agent, events, bus = make_agent(cdp_url=cdp_url)
    t0 = time.monotonic()
    spoken: list[str] = []
    finals: list[str] = []
    timeline: list[dict] = []  # conversation timeline: user -> steps -> final
    screenshots: list[dict] = []  # {step, file, url}
    shot_dir = RESULTS_DIR / "screenshots" / case["file"].replace(".md", "") / (run_id or "latest")
    shot_dir.mkdir(parents=True, exist_ok=True)
    shot_count = 0

    # Phoenix trace reference for this run: a stable session id (epoch seconds)
    # plus a root span whose trace_id we record in the result JSON.
    from opentelemetry import trace as _ot_trace
    from opentelemetry import context as _ot_context
    _session_id = str(int(time.time()))
    _tracer = _ot_trace.get_tracer("voicectl-evals")
    _span = _tracer.start_span(f"eval-case {case['file']}")
    _span.set_attribute("session.id", _session_id)
    _span.set_attribute("eval.case", case["file"])
    _span.set_attribute("eval.intent", case["intent"])
    _token = _ot_context.attach(_ot_trace.set_span_in_context(_span))

    result = {
        "case": case["file"],
        "run_id": run_id,
        "intent": case["intent"],
        "expect": case["expect"],
        "ok": False,
        "final": "",
        "error": "",
        "seconds": 0.0,
        "steps": 0,
        "approvals": 0,
        "errors": [],
        "timeline": [],
        "screenshots": [],
        "session_id": _session_id,
        "trace_id": format(_span.get_span_context().trace_id, "032x"),
        "phoenix_project": TRACING_PROJECT,
        "browser": "mac" if use_mac else "spark",
    }

    async def capture_screenshot(step_text: str):
        """Take a browser screenshot as evidence for this step."""
        nonlocal shot_count
        try:
            shot = await agent.browser.screenshot()
            if shot:
                data, mime = shot
                shot_count += 1
                fname = f"step-{shot_count:02d}.png"
                (shot_dir / fname).write_bytes(data)
                screenshots.append({
                    "step": step_text,
                    "file": str(shot_dir.relative_to(REPO) / fname),
                })
        except Exception:
            pass  # screenshot is best-effort evidence

    async def consume():
        async for ev in agent.stream_turn(case["intent"], complexity=""):
            if isinstance(ev, TextDelta):
                spoken.append(ev.text)
            elif isinstance(ev, Finished):
                finals.append(ev.text)

    # Record user message at the start of the timeline
    timeline.append({"role": "user", "text": case["intent"], "at": 0.0})

    # Capture screenshots DURING the run by hooking into bus events.
    # The agent publishes "step" events as it works; we screenshot after each
    # step's tool call completes, with a short delay to let the page render.
    original_publish = bus.publish
    pending_captures: list[asyncio.Task] = []

    def publish_with_screenshot(type, **data):
        result = original_publish(type, **data)
        if type == "step" and data.get("text"):
            async def delayed_capture(step_text: str):
                await asyncio.sleep(1.0)  # let the page render after the tool call
                await capture_screenshot(step_text)
            pending_captures.append(asyncio.create_task(delayed_capture(data.get("text", ""))))
        return result

    bus.publish = publish_with_screenshot

    try:
        await asyncio.wait_for(consume(), timeout=case["timeout"])
        result["ok"] = True
    except asyncio.TimeoutError:
        result["error"] = f"TIMEOUT after {case['timeout']}s"
        await agent.interrupt()
    except Exception as e:  # noqa: BLE001
        result["error"] = f"{type(e).__name__}: {e}"
    finally:
        bus.publish = original_publish
        # Wait for any pending screenshot captures to complete
        if pending_captures:
            await asyncio.gather(*pending_captures, return_exceptions=True)
        # Close the Phoenix root span for this case run.
        _final_text = finals[-1] if finals else ""
        _span.set_attribute("eval.passed", case["expect"].lower() in _final_text.lower())
        _span.end()
        _ot_context.detach(_token)

    # Build timeline from events (screenshots already captured above)
    for etype, data in events:
        if etype == "step":
            step_text = data.get("text", "")
            failed = data.get("failed", False)
            timeline.append({
                "role": "agent",
                "text": step_text,
                "status": "failed" if failed else "done",
                "at": round(time.monotonic() - t0, 1),
            })
        elif etype == "approval":
            timeline.append({
                "role": "agent",
                "text": f"Approval: {data.get('tool', '?')} — {data.get('status', '?')}",
                "status": "approval",
                "at": round(time.monotonic() - t0, 1),
            })

    result["seconds"] = round(time.monotonic() - t0, 1)
    result["final"] = finals[-1] if finals else ""
    result["spoken"] = "".join(spoken)
    result["steps"] = len([d for t, d in events if t == "step"])
    result["approvals"] = len([d for t, d in events if t == "approval"])
    result["errors"] = [d.get("message", str(d)) for t, d in events if t == "error"]
    result["timeline"] = timeline
    result["screenshots"] = screenshots

    # Score: does the final answer contain the expected substring?
    result["passed"] = case["expect"].lower() in result["final"].lower()

    await agent.browser.close()
    return result


def save_result(result: dict) -> Path:
    """Save result to evals/results/<case>.json + full per-run archive + history index."""
    out = RESULTS_DIR / result["case"].replace(".md", ".json")
    out.write_text(json.dumps(result, indent=2))

    from datetime import datetime, timezone
    ran_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    run_id = result.get("run_id") or ""
    stem = out.stem

    # Full per-run archive: everything the dashboard needs to replay this run.
    if run_id:
        archived = dict(result)
        archived["ran_at"] = ran_at
        arch = RESULTS_DIR / "history" / stem / f"{run_id}.json"
        arch.parent.mkdir(parents=True, exist_ok=True)
        arch.write_text(json.dumps(archived, indent=2))

    # Compact index (JSONL), newest last; readers take the tail.
    hist = RESULTS_DIR / "history" / (stem + ".jsonl")
    hist.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "ran_at": ran_at,
        "run_id": run_id,
        "passed": bool(result.get("passed")),
        "seconds": result.get("seconds"),
        "steps": result.get("steps"),
        "approvals": result.get("approvals"),
        "error": result.get("error", ""),
        "final": (result.get("final") or "")[:300],
        "trace_id": result.get("trace_id", ""),
        "session_id": result.get("session_id", ""),
    }
    with hist.open("a") as f:
        f.write(json.dumps(entry) + "\n")
    return out


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run eval cases")
    parser.add_argument("--case", help="Run only the case whose filename starts with this")
    parser.add_argument("--cases", help="Comma-separated list of case ids (e.g. 001,003)")
    parser.add_argument("--category", help="Run only cases with this category")
    parser.add_argument("--iterations", type=int, default=1,
                        help="Run the selection N times; each iteration is one run per case")
    parser.add_argument("--night", action="store_true",
                        help="Run only cases explicitly allowed for unattended night runs "
                             "(see eval-toggles.json; cases not toggled on are skipped)")
    parser.add_argument("--list", action="store_true", help="List available cases")
    args = parser.parse_args()

    if args.cases:
        # Accept full case ids ("001-youtube-play") or numeric prefixes ("001").
        wanted = {c.strip().split("-")[0] for c in args.cases.split(",") if c.strip()}
        cases = [c for c in load_cases() if c["file"].split("-")[0] in wanted]
    else:
        cases = load_cases(args.case, args.category)
    if args.night:
        night_allowed = set(load_toggles()["night"])
        before = len(cases)
        cases = [c for c in cases if c["file"].replace(".md", "") in night_allowed]
        print(f"Night mode: {len(cases)} of {before} case(s) allowed for unattended runs")
    if not cases:
        print("No cases found" + (f" matching {args.case or args.cases or args.category!r}"
                                 if (args.case or args.cases or args.category) else ""))
        return

    if args.list:
        for c in cases:
            cats = ",".join(c.get("category", [])) or "uncategorized"
            print(f"  [{cats}] {c['file']}: {c['intent'][:60]}")
        return

    iterations = max(1, min(args.iterations or 1, 10))
    total = len(cases) * iterations
    from datetime import datetime, timezone
    started_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    print(f"Running {len(cases)} eval case(s)" + (f" x {iterations} iterations" if iterations > 1 else ""))
    tracing_on = setup_tracing()
    print(f"Phoenix tracing: {'ON -> ' + TRACING_ENDPOINT + ' (project ' + TRACING_PROJECT + ')' if tracing_on else 'OFF (exporter unavailable)'}")
    print("=" * 70)

    write_progress(running=True, iteration=0, iterations=iterations, total=total,
                   completed=0, current="", passed=0, failed=0,
                   started_at=started_at)
    completed = passed_n = failed_n = 0
    seq = 0
    try:
        for it in range(1, iterations + 1):
            for case in cases:
                seq += 1
                run_id = time.strftime("%Y%m%d-%H%M%SZ", time.gmtime()) + f"-{seq:03d}"
                write_progress(running=True, iteration=it, iterations=iterations,
                               total=total, completed=completed, current=case["file"],
                               passed=passed_n, failed=failed_n, started_at=started_at)
                print(f"\nCASE {case['file']} (iter {it}/{iterations}, run {seq}/{total}, {run_id}): "
                      f"{case['intent'][:70]}")
                result = await run_case(case, run_id=run_id)
                out = save_result(result)
                if result["passed"]:
                    passed_n += 1
                else:
                    failed_n += 1
                completed += 1
                write_progress(running=True, iteration=it, iterations=iterations,
                               total=total, completed=completed, current=case["file"],
                               passed=passed_n, failed=failed_n, started_at=started_at)
                status = "PASS" if result["passed"] else "FAIL"
                print(f"  {status} | {result['seconds']}s | {result['steps']} steps | "
                      f"{result['approvals']} approvals")
                if result["error"]:
                    print(f"  ERROR: {result['error']}")
                print(f"  FINAL: {result['final'][:120]!r}")
                print(f"  TRACE: session={result.get('session_id', 'n/a')} trace={result.get('trace_id', 'n/a')}")
                print(f"  Saved: {out}")
    finally:
        write_progress(running=False, iteration=iterations, iterations=iterations,
                       total=total, completed=completed, current="",
                       passed=passed_n, failed=failed_n, started_at=started_at,
                       finished_at=time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()))

    flush_tracing()

    # Summary
    print("\n" + "=" * 70)
    print(f"Runs: {passed_n} passed / {failed_n} failed out of {completed}"
          + (f" ({iterations} iterations)" if iterations > 1 else ""))


if __name__ == "__main__":
    asyncio.run(main())