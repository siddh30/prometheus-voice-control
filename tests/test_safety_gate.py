"""Tests for SafetyGate, RiskWordChecker, and ApprovalPrompt."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pytest
from voicectl.agents.safety_gate import (
    SafetyGate, RiskWordChecker, ApprovalPrompt, RiskAssessment, ApprovalRequest,
)


class TestRiskWordChecker:
    """Tests for RiskWordChecker."""

    def test_safe_words_not_risky(self):
        """Read-only actions are not flagged as risky."""
        checker = RiskWordChecker()

        assert checker.check("Read the page text").is_risky is False
        assert checker.check("Scroll down").is_risky is False
        assert checker.check("Look at the results").is_risky is False
        assert checker.check("Search for jobs").is_risky is False

    def test_risky_words_flagged(self):
        """Risky actions are flagged."""
        checker = RiskWordChecker()

        assert checker.check("Click the Submit button").is_risky is True
        assert checker.check("Press the Buy Now button").is_risky is True
        assert checker.check("Send the message").is_risky is True
        assert checker.check("Delete this item").is_risky is True

    def test_extra_risky_words(self):
        """Custom risky words are detected."""
        checker = RiskWordChecker(extra_risky={"destroy", "remove"})

        assert checker.check("Destroy the database").is_risky is True
        assert checker.check("Remove the file").is_risky is True

    def test_extra_safe_words(self):
        """Custom safe words override risky detection."""
        checker = RiskWordChecker(extra_safe={"preview"})

        # "preview" is safe even though it contains "view"
        assert checker.check("Preview the document").is_risky is False

    def test_safe_words_take_precedence(self):
        """Safe words are checked before risky words."""
        checker = RiskWordChecker()

        # "check" is safe, even though "check out" is risky
        # The safe word check runs first
        result = checker.check("Check the results")
        assert result.is_risky is False


class TestApprovalPrompt:
    """Tests for ApprovalPrompt."""

    @pytest.mark.asyncio
    async def test_no_callback_denies(self):
        """Without a callback, risky actions are denied (safe default)."""
        prompt = ApprovalPrompt()

        request = ApprovalRequest(
            step_description="Click Submit",
            risk_assessment=RiskAssessment(is_risky=True, reason="risky word"),
        )

        approved = await prompt.request_approval(request)
        assert approved is False

    @pytest.mark.asyncio
    async def test_callback_approves(self):
        """Callback can approve."""
        async def approve_all(description: str) -> bool:
            return True

        prompt = ApprovalPrompt(ask_callback=approve_all)

        request = ApprovalRequest(
            step_description="Click Submit",
            risk_assessment=RiskAssessment(is_risky=True),
        )

        approved = await prompt.request_approval(request)
        assert approved is True
        assert request.approved is True

    @pytest.mark.asyncio
    async def test_callback_denies(self):
        """Callback can deny."""
        async def deny_all(description: str) -> bool:
            return False

        prompt = ApprovalPrompt(ask_callback=deny_all)

        request = ApprovalRequest(
            step_description="Click Submit",
            risk_assessment=RiskAssessment(is_risky=True),
        )

        approved = await prompt.request_approval(request)
        assert approved is False

    @pytest.mark.asyncio
    async def test_timeout_denies(self):
        """Timeout results in denial."""
        async def slow_callback(description: str) -> bool:
            import asyncio
            await asyncio.sleep(10)  # Longer than timeout
            return True

        prompt = ApprovalPrompt(ask_callback=slow_callback, timeout_s=0.1)

        request = ApprovalRequest(
            step_description="Click Submit",
            risk_assessment=RiskAssessment(is_risky=True),
        )

        approved = await prompt.request_approval(request)
        assert approved is False


class TestSafetyGate:
    """Tests for SafetyGate."""

    @pytest.mark.asyncio
    async def test_safe_step_passes(self):
        """Safe steps pass without approval."""
        gate = SafetyGate()

        assessment = await gate.check_step("Read the page")
        assert assessment.is_risky is False

    @pytest.mark.asyncio
    async def test_risky_step_flagged(self):
        """Risky steps are flagged."""
        gate = SafetyGate()

        assessment = await gate.check_step("Click the Submit button")
        assert assessment.is_risky is True
        assert assessment.source == "word_list"

    @pytest.mark.asyncio
    async def test_risky_step_requires_approval(self):
        """Risky steps require approval when require_approval_for_risky=True."""
        async def deny(description: str) -> bool:
            return False

        gate = SafetyGate(ask_callback=deny, require_approval_for_risky=True)

        assessment = await gate.check_step("Click Submit")
        approved = await gate.request_approval(assessment, "Click Submit")

        assert approved is False

    @pytest.mark.asyncio
    async def test_risky_step_auto_approved_when_disabled(self):
        """Risky steps are auto-approved when require_approval_for_risky=False."""
        gate = SafetyGate(require_approval_for_risky=False)

        assessment = await gate.check_step("Click Submit")
        approved = await gate.request_approval(assessment, "Click Submit")

        assert approved is True

    @pytest.mark.asyncio
    async def test_approval_cache(self):
        """Approved steps are cached."""
        call_count = 0

        async def approve(description: str) -> bool:
            nonlocal call_count
            call_count += 1
            return True

        gate = SafetyGate(ask_callback=approve)

        assessment = await gate.check_step("Click Submit")

        # First approval
        await gate.request_approval(assessment, "Click Submit")
        assert call_count == 1

        # Second approval should use cache
        await gate.request_approval(assessment, "Click Submit")
        assert call_count == 1  # Not called again

    def test_clear_cache(self):
        """Cache can be cleared."""
        gate = SafetyGate()
        gate._approval_cache["test"] = True

        gate.clear_cache()

        assert len(gate._approval_cache) == 0

    @pytest.mark.asyncio
    async def test_jev_risk_integration(self):
        """JevRisk can override word list results."""
        # Create a mock JevRisk that says "not risky"
        class MockJevRisk:
            def __init__(self):
                self.threshold = 0.4

            def available(self):
                return True

            async def score(self, action: str, page: str = "") -> float:
                return 0.2  # Below threshold: not risky

        gate = SafetyGate(jev_risk=MockJevRisk())

        # Word list says "Submit" is risky, but Jev says it's not
        assessment = await gate.check_step("Click Submit")

        # Jev should override
        assert assessment.is_risky is False
        assert assessment.source == "jev"