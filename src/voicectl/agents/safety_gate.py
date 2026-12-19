"""Safety Gate: risk checking and approval flow for playbook steps.

Phase 4.5 deliverables:
1. SafetyGate class - checks every step for risk before execution
2. ApprovalPrompt - asks the user for approval on risky steps
3. RiskWordChecker - word-list based risk detection
4. Integration with existing approval system (JevRisk second opinion)

The design doc says: "The check must run before every step of a playbook,
not only once."
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Awaitable

from voicectl.agents.risk import JevRisk

log = logging.getLogger("voicectl.agents.safety_gate")

# Risky words that indicate a potentially dangerous action
RISKY_WORDS = re.compile(
    r"\b(apply|submit|send|buy|purchase|pay|order|delete|publish|checkout|check out|"
    r"transfer|place bet|donate|withdraw|upload|connect|post|book|confirm|accept)\b",
    re.I
)

# Words that indicate a step is definitely safe (read-only)
SAFE_WORDS = re.compile(
    r"\b(read|look|see|check|view|scroll|back|forward|navigate|goto|open|search|find)\b",
    re.I
)


@dataclass
class RiskAssessment:
    """Result of assessing a step for risk."""
    is_risky: bool
    reason: str = ""
    source: str = ""  # "word_list", "jev", or ""
    confidence: float = 0.0


@dataclass
class ApprovalRequest:
    """A request for user approval before executing a risky step."""
    step_description: str
    risk_assessment: RiskAssessment
    approved: bool = False
    user_response: str = ""


class RiskWordChecker:
    """Checks for risky words in step descriptions.

    This is the fast, local check that runs before every step.
    It catches obvious risky actions like "apply", "submit", "buy", etc.
    """

    def __init__(self, extra_risky: set[str] | None = None, extra_safe: set[str] | None = None):
        self.risky_words = RISKY_WORDS
        self.safe_words = SAFE_WORDS
        if extra_risky:
            self.risky_words = re.compile(
                self.risky_words.pattern + r"|\b(" + "|".join(extra_risky) + r")\b",
                re.I
            )
        if extra_safe:
            self.safe_words = re.compile(
                self.safe_words.pattern + r"|\b(" + "|".join(extra_safe) + r")\b",
                re.I
            )

    def check(self, description: str) -> RiskAssessment:
        """Check a step description for risky words.

        Args:
            description: The step description (e.g., "Click the Submit button").

        Returns:
            RiskAssessment with is_risky=True if risky words found.
        """
        desc_lower = description.lower()

        # Check for safe words first (read-only actions)
        if self.safe_words.search(desc_lower):
            return RiskAssessment(
                is_risky=False,
                reason="Contains safe/read-only keyword",
                source="word_list"
            )

        # Check for risky words
        match = self.risky_words.search(desc_lower)
        if match:
            return RiskAssessment(
                is_risky=True,
                reason=f"Contains risky keyword: '{match.group()}'",
                source="word_list",
                confidence=0.9
            )

        return RiskAssessment(is_risky=False, source="word_list")


class ApprovalPrompt:
    """Handles user approval flow for risky steps.

    Uses an async callback to ask the user for approval.
    The callback should return True if approved, False otherwise.
    """

    def __init__(
        self,
        ask_callback: Callable[[str], Awaitable[bool]] | None = None,
        timeout_s: float = 120.0,
    ):
        self.ask_callback = ask_callback
        self.timeout_s = timeout_s

    async def request_approval(self, request: ApprovalRequest) -> bool:
        """Ask the user for approval.

        Args:
            request: The ApprovalRequest with step description and risk info.

        Returns:
            True if approved, False otherwise.
        """
        if self.ask_callback is None:
            # No callback: default to denying risky actions (safe default)
            log.warning("No approval callback set, denying risky action: %s", request.step_description)
            return False

        try:
            approved = await asyncio.wait_for(
                self.ask_callback(request.step_description),
                self.timeout_s
            )
            request.approved = approved
            return approved
        except asyncio.TimeoutError:
            log.warning("Approval timeout for: %s", request.step_description)
            return False
        except Exception as e:
            log.error("Approval callback error: %s", e)
            return False


class SafetyGate:
    """Checks every playbook step for risk before execution.

    The gate runs three checks in order:
    1. Word list check (fast, local)
    2. JevRisk second opinion (if available, ~140ms)
    3. User approval (if risky and approved=False by default)

    Usage:
        gate = SafetyGate(jev_risk=JevRisk(), ask_callback=my_ask_fn)

        # Before each step:
        assessment = await gate.check_step("Click the Submit button")
        if assessment.is_risky:
            approved = await gate.request_approval(assessment)
            if not approved:
                # Skip or abort the step
    """

    def __init__(
        self,
        word_checker: RiskWordChecker | None = None,
        jev_risk: JevRisk | None = None,
        ask_callback: Callable[[str], Awaitable[bool]] | None = None,
        require_approval_for_risky: bool = True,
    ):
        self.word_checker = word_checker or RiskWordChecker()
        self.jev_risk = jev_risk
        self.approval_prompt = ApprovalPrompt(ask_callback)
        self.require_approval_for_risky = require_approval_for_risky
        self._approval_cache: dict[str, bool] = {}  # Cache approvals by step description

    async def check_step(self, description: str, page: str = "") -> RiskAssessment:
        """Check a step for risk.

        Args:
            description: The step description.
            page: Current page context (for JevRisk).

        Returns:
            RiskAssessment with the final risk determination.
        """
        # Step 1: Word list check (fast)
        word_result = self.word_checker.check(description)

        if not word_result.is_risky:
            return word_result

        # Step 2: JevRisk second opinion (if available)
        if self.jev_risk is not None and self.jev_risk.available():
            try:
                jev_score = await self.jev_risk.score(description, page)
                if jev_score is not None:
                    # Jev confirms or denies the risk
                    if jev_score >= self.jev_risk.threshold:
                        return RiskAssessment(
                            is_risky=True,
                            reason=f"JevRisk score {jev_score:.2f} >= {self.jev_risk.threshold}",
                            source="jev",
                            confidence=jev_score
                        )
                    else:
                        # Jev says it's not risky, override word list
                        return RiskAssessment(
                            is_risky=False,
                            reason=f"JevRisk score {jev_score:.2f} < {self.jev_risk.threshold} (overrides word list)",
                            source="jev",
                            confidence=1.0 - jev_score
                        )
            except Exception as e:
                log.debug("JevRisk check failed: %s", e)

        # Fall back to word list result
        return word_result

    async def request_approval(self, assessment: RiskAssessment, step_description: str = "") -> bool:
        """Request user approval for a risky step.

        Args:
            assessment: The RiskAssessment that triggered this.
            step_description: Description of the step.

        Returns:
            True if approved, False otherwise.
        """
        if not self.require_approval_for_risky:
            return True

        # Check cache
        cache_key = step_description or assessment.reason
        if cache_key in self._approval_cache:
            return self._approval_cache[cache_key]

        request = ApprovalRequest(
            step_description=step_description or assessment.reason,
            risk_assessment=assessment,
        )

        approved = await self.approval_prompt.request_approval(request)
        self._approval_cache[cache_key] = approved
        return approved

    def clear_cache(self):
        """Clear the approval cache (call at the start of a new playbook run)."""
        self._approval_cache.clear()