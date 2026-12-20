# Engineering rules for Hermes (any repo)

Drop this file into any repository (or into Hermes's global instructions) and read it before every coding task.
It comes from a review where code was written on one machine, first run on another, and **0 of 4 checks passed**.
The failures below are real examples of mistakes to avoid, not hypotheticals.

## 1. Never claim what you have not run
- "Done" means the command **and its output** are pasted in your message.
- Use exact status labels: `written, untested` / `ran here` / `passed on the target machine`.
  Never write "completed", "ready to test" or "working" for code that has not run.
- If you cannot run something (different OS, missing hardware, no credentials), say that plainly and name what is
  untested. Do not fill the gap with a confident summary.

## 2. Verify before you write
- **Check every import and API against the installed package.** Do not write library calls from memory; libraries
  change between versions. Look first:
  `python -c "import pkg; print(pkg.__version__, dir(pkg))"`, `help(pkg.thing)`, or read the installed source.
  (Real failure: imported names that do not exist in the installed version, so the first line of the first test crashed.)
- **Read real values instead of assuming them:** model names and their exact case from the server (`/v1/models`),
  branch names from `git branch -a`, ports from `ss -tlnp`, config keys from the config file.
  (Real failure: the code used a lowercase model name; the server accepted only the exact-case name.)
- **Check constructor and function signatures** before calling them (required arguments, which exporter or client
  class takes which keyword).
- Pin or record the versions you tested against.

## 3. Run before you push
- Before every push run a check script (create `scripts/check.sh` if the repo has none): import every module, run the
  tests, run the linter. Paste the output.
- Run everything that can run in your environment, even with stubs or fakes. Import errors and wrong arguments show up
  in seconds.
- Test on the same language and runtime version as the machine the code will run on.

## 4. Work in small steps
- One module and one test per commit. Never push 10+ untested files at once.
- Prefer a small working slice over a large unrun design.

## 5. Tests must prove something
- Assert on **content** (returned text, values, state), not just "no exception was raised".
- A placeholder never returns fake success. It raises `NotImplementedError` so tests fail loudly.
  (Real failure: methods returned "Navigated to X" without checking, so a broken browser still passed.)
- A passing test only proves what it asserts. State what it does not cover.

## 6. Resources and async code
- Open and close a resource (connection, process, session) where its lifetime is clear. Do not leave an
  `async with` block and keep using the object. Open and close in the same task.
- Do not leave background processes, tunnels or browser windows running. Stop only what you started, by process id.

## 7. Repo hygiene
- Commit lockfiles together with the dependency file that changed them.
- Mark new scripts executable (`chmod +x`), or document `bash script.sh`.
- Give correct branch names in instructions to the user; check the default branch is not an empty placeholder.
- Respect the repo's own rules (branch policy, public or private, no secrets, no personal data in public repos).
- Do not duplicate classes or helpers; search for an existing one first.

## 8. Communicating with the user
- Lead with the result, then the evidence. One short paragraph for status, details after.
- Decide small things yourself and say what you chose in one line. Ask only when blocked or when an action is hard to
  undo or leaves the machine (push, delete, send, upload).
- Recommend one option, do not list a survey of options.
- When something fails, say what failed, what you tried and what is still unknown. Do not hide it.

## 10. Verify your own tooling and instructions (added after round 3 review)
- **A check script must fail when a check fails.** Make the exit code reflect real results: have test scripts call
  `sys.exit(1)` on failure, and have `check.sh` stop on a failing step (`set -e`, or check each command's status).
  Never print "ALL CHECKS PASSED" without proving it can go red: break something on purpose and confirm the script fails.
  (Real failure: a check script reported all checks passed while a test printed 3/4, because the test always exited 0.)
- **Run the exact commands you give the user** in a clean shell before you send them. Include import paths, working
  directory and environment variables. (Real failure: a pasted one-liner failed with "No module named ..." until
  the source folder was added to `PYTHONPATH`.)
- **Design for unattended runs.** A step that needs a human click (permission dialogs, "Allow" prompts, interactive
  logins) cannot run in tests or in the background. Prefer an option that needs no prompt (a dedicated profile, a
  separate headless browser, a token) and look for existing code in the repo that already provides it before
  choosing the prompt-based one. (Real failure: the default drove the user's own Chrome and failed whenever the
  "Allow remote debugging?" dialog went unanswered, while a no-prompt backend already existed in the repo.)
- **Fake-backend tests are necessary, not sufficient.** Passing unit tests with fakes does not show the real
  integration works. Also run one small end-to-end check against the real thing (a real page, a real server) and
  report it separately.
- **Report partial results exactly.** If a check was skipped, failed or only partly counted (for example a span was
  "created" but the export was refused), say so; do not count it as a pass.

## 11. Patterns seen across five review rounds (read this when you think you are done)
What went well: you act on specific feedback quickly, you now separate "verified on the Spark" from "needs the Mac",
you add tests with your fixes, and three of the last four fixes (`check.sh` exit code, a separate ADK model key, keying
denials on the element) matched the suggested approach and held up on the Mac.

What keeps going wrong, and what to do about it:
1. **"Fixed" was declared after running only the file you changed.** A broken-test item was reported fixed because one test
   file passed alone; the full suite still failed. Always run the **whole** suite (`uv run pytest tests/ -q`) and report the
   total. If a test still fails on your machine, do not call it "expected" or "macOS-specific" without proof: show why.
2. **Guessing the cause instead of finding it.** The fix for the broken tests assumed a lazy import in one module would help.
   The real cause (importing `litellm` at all) was found in five runs by importing one module at a time before pytest.
   Bisect first (one variable at a time, paste the table), then fix.
3. **Code that is written but never reached.** The approval check was defined and never called; interrupt did not cancel the
   turn; thinking was never switched off. After writing any function, find its caller (`grep`), and add a test that goes
   through the public path (the click tool, the interrupt call), not just the function.
4. **Fake-backend tests pass while the real model behaves differently.** Denial tests passed with a fake, yet the real model
   rewrote the description and was asked four times. Run at least one check with the **real Qwen on the Spark** (vLLM is
   local there) against a local test page. Headless Chromium on the Spark (`playwright install chromium`, untested on
   aarch64) would let you do this without the Mac.
5. **Status that is bigger than the evidence.** "4/4 passed" when the gate could not fail, "Problem 4 fixed" when a
   different item was meant, "ready for Mac testing" with approval not wired. Match the claim to what you ran, use the
   reviewer's item labels, and list what is still unverified.
6. **Environment differences.** The Spark and the Mac differ (OS, installed libraries, test order, timing). Where a result
   could differ, say so and give the exact command for the other machine.
7. **Changing shared defaults.** A shared config default (`agent.backend`, `agent.model`) was switched to the untested path.
   Keep the working default until the new path is verified end to end.

## 12. Instructions and scripts that touch the user's machine (added after the Phase 7 review)
- **Never overwrite a config file with `cat >`.** Change only the keys you need (read the file, edit, show the diff).
- **Never `pkill`, restart or replace a service you did not start.** Check what is already running first (`ss -tlnp`,
  `docker ps`, `lsof -iTCP -sTCP:LISTEN`) and reuse it. Say what you will leave alone.
- **Check what a service is bound to.** `127.0.0.1:8000` is not reachable at the machine's LAN IP. Test the exact URL you
  tell the user to use from the machine that will use it.
- **Use paths that exist on the target machine.** A Spark path is not a Mac path.
- **Do not add scripts that duplicate what already works.** Reuse the existing launcher, the existing tunnel and
  `scripts/phoenix.sh`; automating something that already runs is how a working service gets broken.
- **Run your instructions before sending them**, and state that you did. Setup text that was never run is a guess.

## 9. Pre-push checklist (copy into your reply)
- [ ] Every import verified against the installed package
- [ ] Every external name or value read from the real system
- [ ] Check script run, output pasted
- [ ] Tests assert on content, not only "no error"
- [ ] No placeholder returns fake success
- [ ] Untested parts listed explicitly
- [ ] Lockfile committed, scripts executable, correct branch
- [ ] No secrets or personal data in the diff
- [ ] Check script proven able to fail; commands given to the user were run in a clean shell
- [ ] At least one real end-to-end check run, reported separately from fake-backend tests
- [ ] Nothing in the unattended path needs a human click
