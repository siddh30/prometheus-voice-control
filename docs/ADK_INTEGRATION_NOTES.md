# Phase 3 (Google ADK) integration: what failed on the Mac, and lessons for Hermes

Written after the first real run of `scripts/test_phase3.py` on the Mac (Python 3.14.8,
google-adk 2.17.1, litellm 1.114.2, mcp 2.3.0, vLLM serving `Qwen4-35B-A3B` through an SSH tunnel).
The Phase 3 code was written on the Spark and had never been executed. **It did not run on the first try:
0 of 4 checks passed.** Everything below was observed in that run unless marked "unverified".

## Fixed in this branch
| Problem | Fix |
|---|---|
| `from google.adk.tools import Toolset` raised `ImportError`. No such name exists in google-adk 2.17.1. | Removed. It was unused. |
| `from google.adk.tools.mcp_toolset import McpToolset`: that module does not exist (`ModuleNotFoundError`). | `from google.adk.tools.mcp_tool import McpToolset`. This is the path the package really exports. |

After the fix the test script imports cleanly and reaches its four checks.

## Failed on the first run, fixed in the second commit (test_phase3.py then reports 4/4)
1. **LiteLLM check: model name case.** The server's only valid name is `Qwen4-35B-A3B` (see `GET /v1/models`).
   The code and `config/litellm_config.yaml` use `qwen4-35b-a3b`. vLLM names are case-sensitive and the
   error was: `The model qwen4-35b-a3b does not exist. Valid aliases: Qwen4-35B-A3B`.
   Appears in `google_adk_agent.py` (default `agent.model`), `scripts/test_phase3.py`, `config/litellm_config.yaml`.
2. **MCP browser check: session is closed before it is used.** `MCPBrowserClient.connect()` in
   `mcp_browser.py` opens `stdio_client` and `ClientSession` with `async with`, stores the session, then leaves
   the `with` blocks, which closes the connection. The next call fails with `Connection closed` and the test
   then crashes with `'TaskGroup' object has no attribute '_exceptions'`. The connection must stay open for
   the client's lifetime (hold the contexts in an `AsyncExitStack` and close them in `close()`).
   The `_exceptions` error comes from inside the MCP or anyio cleanup. A Python 3.14 incompatibility is
   unverified; check once the first bug is fixed.
3. **Slot router check: wrong `Config` construction.** `Config` is a dataclass with a required `raw` dict
   (`src/voicectl/core/config.py`). The test calls `Config()`. Use `Config(raw={})` or load the real config.
4. **Phoenix check: wrong exporter argument.** `phoenix_tracer.py:48` passes `insecure=True` to the **HTTP**
   `OTLPSpanExporter`. Only the gRPC exporter has `insecure`; the HTTP one rejects it. Drop the argument
   (an `http://` endpoint already means plaintext).

## Other problems found by reading the code (not yet hit at runtime; unverified)
- `google_adk_agent.py` passes `model=litellm.completion` to `Agent(...)`. ADK expects a model name string or a
  `google.adk.models.lite_llm.LiteLlm(model=..., api_base=...)` object (that class does import).
- `_get_browser_backend()` returns `None`, so `build_browser_server(None)` will fail once reached.
- `google_adk_agent.py` defines its own `SlotRouter` and `MCPBrowserClient` that duplicate
  `slot_router.py` and `mcp_browser.py`. The test imports `SlotRouter` from the wrong one. Keep one copy.
- `uv.lock` was stale: `pyproject.toml` gained dependencies but the lock was not regenerated, so `uv sync`
  rewrote about 2000 lines. Commit the lock together with `pyproject.toml`.
- `scripts/install_deps.sh` and the other new scripts were committed without the executable bit
  (`./scripts/install_deps.sh` gives "permission denied"; `bash scripts/install_deps.sh` works).
- The "test on Mac" message said `git pull origin main`. `main` on the remote is an empty branch; the work is
  on `single-mode`.

## Rules for next time
1. **Do not report "COMPLETED" for code that has never run.** Mark phases as "written, untested" until a test
   has passed, and say which environment it ran in. The Phase 1 to 3 "✅ COMPLETED" status was wrong.
2. **Check every import against the installed package** before writing code that uses it:
   `uv run python -c "import pkg; print(dir(pkg))"`. Do not rely on memory of a library's API; ADK and MCP
   change between major versions.
3. **Run the script you write**, even on the Spark with a stub. Import errors and wrong constructor arguments
   (failures 3 and 4) show up in seconds.
4. **Read the server's real values** (`/v1/models`, `docker ps`, ports) instead of assuming names or casing.
5. **Test with the same Python version as the target.** The Mac venv is Python 3.14.
6. **Commit the lockfile with the dependency change, make scripts executable (`chmod +x`), and give the right
   branch name** in any instructions for the user.
7. Placeholder classes that return fake success strings ("Navigated to ...") hide missing work. Raise
   `NotImplementedError` instead so tests fail loudly.

## Open problem: the MCP browser check passes without proving anything
After the four fixes `test_phase3.py` reports 4/4, but the MCP browser result is **not trustworthy**:
- `MCPBrowserClient.navigate()` ignores the tool result and always returns `"Navigated to <url>"` unless an
  exception is raised, so it cannot report a failed navigation. The same is true of `click`, `type_text`.
- Calling `session.call_tool("browser_navigate", ...)` directly (one task, no wrappers) connected, then did not
  return for 75 seconds, with a Playwright Chrome window open. Cause unknown (unverified guesses: the browser
  waiting on something, or a Python 3.14 / mcp 2.3.0 issue). The test script's own call returned quickly, so the
  behaviour is inconsistent; reproduce before trusting it.
- The stdio connection must be opened and closed **in the same asyncio task** (anyio cancel scopes). Wrapping
  `connect()` and `close()` in separate `asyncio.wait_for(...)` calls hung forever.
- Tool names and arguments in `mcp_browser.py` (`browser_click` with `selector`, `browser_screenshot`,
  `browser_read`) were written from memory. Read the real list with `session.list_tools()` first.
- Rule: a test that checks only "no exception" is not a pass. Assert on the returned page text.

## Recommendation: drop Playwright MCP, use the repo's own browser backends (proposal, untested)
Why not MCP:
- It launches its own fresh Chrome, not the user's logged-in Chrome. That breaks decision 2 (real Chrome by default)
  and the dedicated-profile plan (decision 9). Pointing it at the real Chrome needs `--cdp-endpoint`, which is what
  `src/voicectl/agents/devtools.py` already does, plus an extra process in between.
- The extra hop is hard to debug (same-task connection rule, an unexplained 75 s hang, hard-coded success strings).

What to do instead:
1. In `google_adk_agent.py`, make `_get_browser_backend()` return `default_browser(config)` from `agents/browser.py`
   (it currently returns `None`).
2. Wrap each backend method (goto, read, click, type, screenshot) as a plain ADK `FunctionTool`. No subprocess.
3. Return real results (page text or an error) and make the test assert on them.
4. Use the DevTools path for `browser_upload`.
5. Use Playwright only headless on the Spark for the evaluation set, never against the user's Chrome.

Not yet done: nobody has run `devtools.py` or `chrome.py` in this work, and none of it is tested against Qwen.
First step: run the existing DevTools backend once against Chrome and see whether it works.
