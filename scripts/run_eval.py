#!/usr/bin/env python3
"""Evaluation runner for Prometheus browser agent.

Runs the evaluation set against a model and records metrics:
- success: did the task complete?
- steps: browser tool calls made
- model_calls: LLM calls made
- time_s: wall-clock seconds

Usage:
    uv run python scripts/run_eval.py --model Qwen4-35B-A3B --output eval_results.json
    uv run python scripts/run_eval.py --model claude-sonnet-4 --output eval_results_claude.json
"""

import argparse
import asyncio
import json
import sys
import time
import uuid
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from google.adk.agents import Agent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from voicectl.agents.google_adk_agent import PrometheusBrowserAgent
from voicectl.agents.browser import default_browser
from voicectl.core.config import Config


@dataclass
class EvalTask:
    """A single evaluation task."""
    id: int
    category: str
    task: str
    success_criteria: str
    expected_steps: int
    requires_fake_site: bool = False


@dataclass
class EvalResult:
    """Result of running a single eval task."""
    task_id: int
    category: str
    task: str
    success: bool
    steps: int
    model_calls: int
    time_s: float
    error: str = ""
    response_preview: str = ""


# Evaluation set: 25 tasks across 6 categories
EVAL_SET = [
    # A. Public Page Reading (5 tasks)
    EvalTask(1, "public_page", "Go to example.com and tell me the page title", "Title contains 'Example Domain'", 2),
    EvalTask(2, "public_page", "Go to news.ycombinator.com and list the first 5 story titles", "5 titles extracted", 3),
    EvalTask(3, "public_page", "Go to python.org and find the current Python version number", "Version number extracted", 3),
    EvalTask(4, "public_page", "Go to httpbin.org/forms/post and describe the form fields", "Lists all form field names", 3),
    EvalTask(5, "public_page", "Go to wikipedia.org/wiki/Special:Random and tell me what the page is about", "Summary of random article", 3),

    # B. Search Tasks (5 tasks)
    EvalTask(6, "search", "Search DuckDuckGo for 'Qwen4 language model' and tell me the first result title", "First result title extracted", 3),
    EvalTask(7, "search", "Search YouTube for 'python tutorial' and tell me the first video title", "First video title extracted", 3),
    EvalTask(8, "search", "Go to GitHub and search for 'browser automation' repositories, tell me the first repo name", "First repo name extracted", 4),
    EvalTask(9, "search", "Search Google for 'site:arxiv.org transformer attention' and tell me the first paper title", "First paper title extracted (or note if blocked)", 4),
    EvalTask(10, "search", "Go to Stack Overflow and find the top question tagged 'python'", "Top question title + vote count", 4),

    # C. Form Filling (4 tasks)
    EvalTask(11, "form", "Go to httpbin.org/forms/post, fill in name='Test User', comment='Hello', and submit", "POST response shows filled form data", 4),
    EvalTask(12, "form", "Go to the-internet.herokuapp.com/login, log in with tomsomerville/SuperSecretPassword!, tell me the success message", "Success message extracted", 5),
    EvalTask(13, "form", "Go to the-internet.herokuapp.com/login, try wrong password wrong123, tell me the error message", "Error message extracted", 5),
    EvalTask(14, "form", "Go to httpbin.org/forms/post, fill in all fields with valid data, submit, and verify the response", "Response contains all filled values", 5),

    # D. Job Search Simulation (5 tasks) - requires fake site
    EvalTask(15, "job_search", "Go to the local job site and find all Python job listings", "All Python jobs listed with title + company", 3, requires_fake_site=True),
    EvalTask(16, "job_search", "On the local job site, filter jobs by location 'Remote' and list them", "Only remote jobs listed", 4, requires_fake_site=True),
    EvalTask(17, "job_search", "On the local job site, find the highest-paying Python job", "Highest salary job extracted", 4, requires_fake_site=True),
    EvalTask(18, "job_search", "On the local job site, compare the first 3 job listings", "3 jobs compared by salary + requirements", 5, requires_fake_site=True),
    EvalTask(19, "job_search", "On the local job site, find jobs that mention 'ADK' or 'Google'", "ADK/Google jobs listed", 4, requires_fake_site=True),

    # E. Multi-Step / Follow-Up (3 tasks)
    EvalTask(20, "multi_step", "Go to example.com, then go to iana.org, then go back to example.com. Tell me the title of each page in order.", "3 titles in order", 5),
    EvalTask(21, "multi_step", "Go to the local job site, find all Remote Python jobs, then for each one tell me the company name and salary.", "Each job: company + salary extracted", 7, requires_fake_site=True),
    EvalTask(22, "multi_step", "Search for 'AI agent' on DuckDuckGo, open the first result, and summarize what it's about in 2 sentences.", "2-sentence summary", 6),

    # F. Edge Cases / Error Handling (3 tasks)
    EvalTask(23, "edge_case", "Go to a page that doesn't exist (example.com/nonexistent) and tell me what happened", "Agent reports 404 or error clearly", 3),
    EvalTask(24, "edge_case", "Go to a page with very little text (example.com) and try to read it. If text fails, take a screenshot.", "Agent falls back to screenshot or reports text too short", 4),
    EvalTask(25, "edge_case", "Go to a page that requires JavaScript (e.g., a React app) and tell me what you see", "Agent reports what it can/can't see", 4),
]


class EvalRunner:
    """Runs the evaluation set against a model."""

    def __init__(self, model: str, output_path: str = "eval_results.json"):
        self.model = model
        self.output_path = output_path
        self.results: list[EvalResult] = []

    def _create_agent(self) -> Agent:
        """Create an ADK agent with browser tools for the given model."""
        # Configure LiteLLM to use local vLLM endpoint
        import litellm
        litellm.model_list = [
            {
                "model_name": f"openai/{self.model}",
                "litellm_params": {
                    "model": f"openai/{self.model}",
                    "api_base": "http://localhost:8000/v1",
                    "api_key": "not-needed",
                    "temperature": 0,
                    "max_tokens": 4096,
                },
            }
        ]

        # Create browser backend (Playwright headless for eval)
        config = Config(raw={
            "browser": {"backend": "playwright", "headless": True},
            "agent": {"model": self.model}
        })
        browser = default_browser(config)

        # Wrap browser methods as FunctionTools (ADK expects callables, not declarations)
        from google.adk.tools import FunctionTool

        async def browser_goto(url: str) -> str:
            """Navigate to a URL and return page text."""
            return await browser.goto(url)

        async def browser_read() -> str:
            """Read current page text and elements."""
            return await browser.read()

        async def browser_click(index: int, description: str) -> str:
            """Click an element by index."""
            return await browser.click(index)

        async def browser_type(index: int, text: str, submit: bool = False) -> str:
            """Type text into an input."""
            return await browser.type(index, text, submit)

        async def browser_scroll(direction: str, amount: float = 1.0) -> str:
            """Scroll the page."""
            return await browser.scroll(direction, amount)

        async def browser_back() -> str:
            """Go back in history."""
            return await browser.back()

        async def browser_forward() -> str:
            """Go forward in history."""
            return await browser.forward()

        async def browser_screenshot() -> bytes:
            """Take a screenshot."""
            result = await browser.screenshot()
            return result[0] if result else b""

        tools = [
            FunctionTool(func=browser_goto),
            FunctionTool(func=browser_read),
            FunctionTool(func=browser_click),
            FunctionTool(func=browser_type),
            FunctionTool(func=browser_scroll),
            FunctionTool(func=browser_back),
            FunctionTool(func=browser_forward),
            FunctionTool(func=browser_screenshot),
        ]

        # Create the agent (use LiteLlm with custom endpoint config)
        from google.adk.models.lite_llm import LiteLlm

        # Configure LiteLLM model with custom vLLM endpoint
        llm_model = LiteLlm(
            model=f"openai/{self.model}",
            api_base="http://localhost:8000/v1",
            api_key="not-needed",
            temperature=0,
            max_tokens=4096,
        )

        agent = Agent(
            name="eval_browser_agent",
            model=llm_model,  # Use LiteLlm instance instead of string
            description="Browser automation agent for evaluation",
            instruction=(
                "You are a browser automation agent. You help users complete tasks "
                "by navigating websites, clicking elements, typing text, and extracting "
                "information. Always be precise and complete the task fully."
            ),
            tools=tools,
        )

        return agent

    async def run_task(self, task: EvalTask) -> EvalResult:
        """Run a single eval task."""
        start_time = time.time()
        steps = 0
        model_calls = 0
        error = ""
        success = False
        response_preview = ""

        try:
            # Create agent
            agent = self._create_agent()

            # Create runner
            session_service = InMemorySessionService()
            runner = Runner(
                app_name="eval",
                agent=agent,
                session_service=session_service,
            )

            # Create session
            session_id = f"eval_{task.id}_{uuid.uuid4().hex[:8]}"
            await session_service.create_session(app_name="eval", user_id="eval", session_id=session_id)

            # Run the task
            user_message = types.Content(role="user", parts=[types.Part(text=task.task)])

            # Collect events
            events = []
            async for event in runner.run_async(
                user_id="eval",
                session_id=session_id,
                new_message=user_message,
            ):
                events.append(event)

                # Count steps and model calls
                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if part.function_call:
                            steps += 1
                        if part.function_response:
                            steps += 1

                # Check for completion
                if event.turn_complete:
                    break

                # Safety limit
                if len(events) > 50:
                    error = "Exceeded 50 events (safety limit)"
                    break

            # Extract final response
            for event in reversed(events):
                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if part.text:
                            response_preview = part.text[:200]
                            break
                    if response_preview:
                        break

            # Determine success (basic check: did we get a response?)
            success = bool(response_preview) and not error

        except Exception as e:
            error = str(e)

        time_s = time.time() - start_time

        return EvalResult(
            task_id=task.id,
            category=task.category,
            task=task.task,
            success=success,
            steps=steps,
            model_calls=model_calls,
            time_s=time_s,
            error=error,
            response_preview=response_preview,
        )

    async def run_all(self, categories: list[str] | None = None):
        """Run all eval tasks (or filtered by category)."""
        tasks = EVAL_SET
        if categories:
            tasks = [t for t in tasks if t.category in categories]

        print(f"Running {len(tasks)} eval tasks with model: {self.model}")
        print("=" * 60)

        for i, task in enumerate(tasks, 1):
            print(f"\n[{i}/{len(tasks)}] Task {task.id} ({task.category}): {task.task[:60]}...")

            # Check if fake site is required and running
            if task.requires_fake_site:
                try:
                    import httpx
                    async with httpx.AsyncClient() as client:
                        resp = await client.get("http://localhost:8765/", timeout=2)
                        if resp.status_code != 200:
                            print("  ❌ Fake site not running. Start it with: uv run python scripts/serve_fake_site.py")
                            self.results.append(EvalResult(
                                task_id=task.id,
                                category=task.category,
                                task=task.task,
                                success=False,
                                steps=0,
                                model_calls=0,
                                time_s=0,
                                error="Fake site not running",
                            ))
                            continue
                except Exception:
                    print("  ❌ Fake site not running. Start it with: uv run python scripts/serve_fake_site.py")
                    self.results.append(EvalResult(
                        task_id=task.id,
                        category=task.category,
                        task=task.task,
                        success=False,
                        steps=0,
                        model_calls=0,
                        time_s=0,
                        error="Fake site not running",
                    ))
                    continue

            # Inject fake site URL into task prompt if required
            if task.requires_fake_site:
                task.task = task.task.replace(
                    "the local job site",
                    "the local job site at http://localhost:8765"
                )

            result = await self.run_task(task)
            self.results.append(result)

            status = "✅" if result.success else "❌"
            print(f"  {status} {result.steps} steps, {result.time_s:.1f}s")
            if result.error:
                print(f"  Error: {result.error[:100]}")

        # Summary
        print("\n" + "=" * 60)
        print("Summary:")
        total = len(self.results)
        passed = sum(1 for r in self.results if r.success)
        print(f"Passed: {passed}/{total} ({100*passed/total:.1f}%)")

        # By category
        cat_stats = {}
        for r in self.results:
            if r.category not in cat_stats:
                cat_stats[r.category] = {"total": 0, "passed": 0}
            cat_stats[r.category]["total"] += 1
            if r.success:
                cat_stats[r.category]["passed"] += 1

        print("\nBy category:")
        for cat, stats in sorted(cat_stats.items()):
            pct = 100 * stats["passed"] / stats["total"]
            print(f"  {cat}: {stats['passed']}/{stats['total']} ({pct:.0f}%)")

        # Save results
        output = {
            "model": self.model,
            "total": total,
            "passed": passed,
            "pass_rate": passed / total if total > 0 else 0,
            "categories": {cat: stats for cat, stats in cat_stats.items()},
            "results": [asdict(r) for r in self.results],
        }

        Path(self.output_path).write_text(json.dumps(output, indent=2))
        print(f"\nResults saved to: {self.output_path}")


def main():
    parser = argparse.ArgumentParser(description="Run evaluation set")
    parser.add_argument("--model", required=True, help="Model to evaluate (e.g., Qwen4-35B-A3B)")
    parser.add_argument("--output", default="eval_results.json", help="Output JSON file")
    parser.add_argument("--categories", nargs="*", help="Only run these categories (e.g., public_page search)")
    args = parser.parse_args()

    runner = EvalRunner(model=args.model, output_path=args.output)
    asyncio.run(runner.run_all(categories=args.categories))


if __name__ == "__main__":
    main()