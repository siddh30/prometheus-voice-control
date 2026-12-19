"""Tests for RouteMatcher and DomainKnowledgeInjector."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pytest
from voicectl.agents.route_matcher import RouteMatcher, DomainKnowledgeInjector
from voicectl.core.learnings import LearningStore


@pytest.fixture
def learnings():
    """Create a temporary LearningStore for testing."""
    with tempfile.TemporaryDirectory() as tmpdir:
        store = LearningStore(Path(tmpdir) / "test_learnings.db")
        yield store


@pytest.fixture
def route_matcher(learnings):
    """Create a RouteMatcher with a fresh LearningStore."""
    return RouteMatcher(learnings)


@pytest.fixture
def knowledge_injector():
    """Create a DomainKnowledgeInjector."""
    return DomainKnowledgeInjector("docs/domain-knowledge")


class TestRouteMatcher:
    """Tests for RouteMatcher."""

    def test_find_similar_empty(self, route_matcher):
        """No routes recorded means no matches."""
        results = route_matcher.find_similar("find jobs on LinkedIn")
        assert results == []

    def test_record_and_find_route(self, route_matcher):
        """A recorded route can be found by a similar task."""
        # Record a route
        route_matcher.record_outcome(
            task="search for python jobs on LinkedIn",
            host="linkedin.com",
            failed=[("browser_click", "filter button")],
            worked=[("browser_goto", "linkedin.com/jobs/search?keywords=python")],
        )

        # Find similar
        results = route_matcher.find_similar("find python developer jobs", "linkedin.com")

        # Should find the route (word overlap matching)
        assert len(results) >= 1
        # The route should mention LinkedIn and jobs
        assert any("linkedin" in str(r).lower() or "job" in str(r).lower() for r in results)

    def test_get_lessons(self, route_matcher, learnings):
        """Lessons recorded in the store are retrieved."""
        learnings.add_learning("linkedin", "Use the search URL directly, not the filter button")

        lessons = route_matcher.get_lessons("linkedin jobs")

        assert len(lessons) >= 1
        assert any("search URL" in lesson for lesson in lessons)


class TestDomainKnowledgeInjector:
    """Tests for DomainKnowledgeInjector."""

    def test_find_for_site_linkedin(self, knowledge_injector):
        """LinkedIn site knowledge is found."""
        knowledge = knowledge_injector.find_for_site("linkedin.com")

        assert knowledge != ""
        assert "LinkedIn" in knowledge or "linkedin" in knowledge.lower()

    def test_find_for_site_gmail(self, knowledge_injector):
        """Gmail site knowledge is found."""
        knowledge = knowledge_injector.find_for_site("gmail.com")

        assert knowledge != ""
        assert "Gmail" in knowledge or "gmail" in knowledge.lower()

    def test_find_for_site_unknown(self, knowledge_injector):
        """Unknown site returns empty string."""
        knowledge = knowledge_injector.find_for_site("unknownsite.com")

        assert knowledge == ""

    def test_find_for_task_job_search(self, knowledge_injector):
        """Job search task knowledge is found."""
        knowledge = knowledge_injector.find_for_task("search for jobs")

        assert knowledge != ""
        assert "job" in knowledge.lower()

    def test_find_for_task_email(self, knowledge_injector):
        """Email task knowledge is found."""
        knowledge = knowledge_injector.find_for_task("compose an email")

        assert knowledge != ""
        assert "email" in knowledge.lower() or "gmail" in knowledge.lower()

    def test_find_for_task_unknown(self, knowledge_injector):
        """Unknown task returns empty string."""
        knowledge = knowledge_injector.find_for_task("do something random")

        assert knowledge == ""

    def test_inject_combines_site_and_task(self, knowledge_injector):
        """Injection combines site and task knowledge."""
        injected = knowledge_injector.inject(
            site="linkedin.com",
            task="search for jobs"
        )

        # Should contain knowledge (may be same file for LinkedIn + jobs)
        assert injected != ""

    def test_inject_site_only(self, knowledge_injector):
        """Injection with only site works."""
        injected = knowledge_injector.inject(site="gmail.com")

        assert injected != ""
        assert "Gmail" in injected or "gmail" in injected.lower()

    def test_inject_task_only(self, knowledge_injector):
        """Injection with only task works."""
        injected = knowledge_injector.inject(task="review a pull request")

        assert injected != ""
        assert "pull request" in injected.lower() or "PR" in injected

    def test_caching(self, knowledge_injector):
        """Files are cached after first load."""
        # Load twice
        knowledge1 = knowledge_injector.find_for_site("linkedin.com")
        knowledge2 = knowledge_injector.find_for_site("linkedin.com")

        assert knowledge1 == knowledge2
        assert len(knowledge_injector._cache) >= 1