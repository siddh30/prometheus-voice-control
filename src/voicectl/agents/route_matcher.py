"""Route Matcher: matches current task to similar past routes in the learnings database.

Phase 4.4 deliverables:
1. RouteMatcher class - finds similar past routes for a given task
2. DomainKnowledgeInjector - injects relevant domain knowledge from docs/domain-knowledge/
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from voicectl.core.learnings import LearningStore

log = logging.getLogger("voicectl.agents.route_matcher")


class RouteMatcher:
    """Matches current tasks to similar past routes.

    Uses the LearningStore's route matching but provides a cleaner interface
    for the playbook to query past experience.
    """

    def __init__(self, learnings: LearningStore):
        self.learnings = learnings

    def find_similar(self, task: str, site: str = "", limit: int = 3) -> list[dict[str, Any]]:
        """Find past routes similar to this task.

        Args:
            task: The current task description.
            site: The site/host (e.g., "linkedin.com").
            limit: Maximum number of routes to return.

        Returns:
            List of matching routes with goal, what failed, what worked.
        """
        # Use the existing relevant_routes but parse the output
        route_strings = self.learnings.relevant_routes(task, site, limit)

        results = []
        for route_str in route_strings:
            # Parse the route string format:
            # "On {host}, for a task like \"{goal}\": {failed} failed. What worked instead: {worked}"
            match = re.match(
                r'On ([^,]+), for a task like "([^"]+)": (.+?) failed\. What worked instead: (.+?)(?:\s+\(worked (\d+) times\))?\.?$',
                route_str
            )
            if match:
                results.append({
                    "host": match.group(1),
                    "goal": match.group(2),
                    "failed": match.group(3),
                    "worked": match.group(4),
                    "hits": int(match.group(5)) if match.group(5) else 1,
                })
            else:
                # Fallback: return the raw string
                results.append({"raw": route_str})

        return results

    def record_outcome(self, task: str, host: str, failed: list[tuple[str, str]],
                       worked: list[tuple[str, str]]) -> bool:
        """Record a route outcome.

        Args:
            task: The task description.
            host: The site/host.
            failed: List of (tool, key) tuples that failed.
            worked: List of (tool, key) tuples that worked.

        Returns:
            True if this was a new route, False if it strengthened an existing one.
        """
        return self.learnings.record_route(host, task, failed, worked)

    def get_lessons(self, task: str, limit: int = 5) -> list[str]:
        """Get relevant lessons for this task.

        Args:
            task: The task description.
            limit: Maximum number of lessons.

        Returns:
            List of lesson strings.
        """
        return self.learnings.relevant_learnings(task, limit)


class DomainKnowledgeInjector:
    """Injects domain knowledge from docs/domain-knowledge/ into prompts.

    Loads knowledge files for specific sites or task types and injects
    them when the playbook is working on that site or task type.
    """

    # Map of site patterns to knowledge files
    SITE_KNOWLEDGE = {
        "linkedin.com": "linkedin_job_search.md",
        "linkedin": "linkedin_job_search.md",
        "gmail.com": "gmail_compose.md",
        "gmail": "gmail_compose.md",
        "github.com": "github_pr_review.md",
        "github": "github_pr_review.md",
    }

    # Map of task patterns to knowledge files
    TASK_KNOWLEDGE = {
        "job search": "linkedin_job_search.md",
        "job": "linkedin_job_search.md",
        "email": "gmail_compose.md",
        "compose": "gmail_compose.md",
        "pull request": "github_pr_review.md",
        "pr review": "github_pr_review.md",
        "code review": "github_pr_review.md",
    }

    def __init__(self, knowledge_dir: Path | str = "docs/domain-knowledge"):
        self.knowledge_dir = Path(knowledge_dir)
        self._cache: dict[str, str] = {}

    def _load_file(self, filename: str) -> str:
        """Load a knowledge file, caching the result."""
        if filename in self._cache:
            return self._cache[filename]

        path = self.knowledge_dir / filename
        if not path.exists():
            log.warning("Domain knowledge file not found: %s", path)
            return ""

        content = path.read_text()
        self._cache[filename] = content
        return content

    def find_for_site(self, site: str) -> str:
        """Find domain knowledge for a specific site.

        Args:
            site: The site/host (e.g., "linkedin.com").

        Returns:
            Domain knowledge content, or empty string if none found.
        """
        site_lower = site.lower().removeprefix("www.")

        # Try exact match first
        if site_lower in self.SITE_KNOWLEDGE:
            return self._load_file(self.SITE_KNOWLEDGE[site_lower])

        # Try partial match
        for pattern, filename in self.SITE_KNOWLEDGE.items():
            if pattern in site_lower:
                return self._load_file(filename)

        return ""

    def find_for_task(self, task: str) -> str:
        """Find domain knowledge for a task type.

        Args:
            task: The task description.

        Returns:
            Domain knowledge content, or empty string if none found.
        """
        task_lower = task.lower()

        for pattern, filename in self.TASK_KNOWLEDGE.items():
            if pattern in task_lower:
                return self._load_file(filename)

        return ""

    def inject(self, site: str = "", task: str = "") -> str:
        """Inject relevant domain knowledge.

        Tries site-specific knowledge first, then task-specific.

        Args:
            site: The site/host.
            task: The task description.

        Returns:
            Combined domain knowledge, or empty string if none found.
        """
        parts = []

        if site:
            site_knowledge = self.find_for_site(site)
            if site_knowledge:
                parts.append(f"## Domain Knowledge for {site}\n\n{site_knowledge}")

        if task:
            task_knowledge = self.find_for_task(task)
            if task_knowledge and task_knowledge not in parts:
                parts.append(f"## Domain Knowledge for this Task\n\n{task_knowledge}")

        return "\n\n".join(parts)