"""Slot router for two-slot design.

Routes requests to either the fast slot (simple tasks) or planner slot (complex tasks).
"""

from __future__ import annotations

import logging
from typing import Literal

from voicectl.core.config import Config

log = logging.getLogger("voicectl.agents.slot_router")

Complexity = Literal["single", "multi", "extended"]


class SlotRouter:
    """Routes requests to planner or fast slot based on complexity.

    The two-slot design allows:
    - Fast slot: Simple, single-step tasks (click, open, navigate)
    - Planner slot: Complex, multi-step tasks that need planning
    """

    def __init__(self, config: Config):
        """Initialize the slot router.

        Args:
            config: Configuration object
        """
        self.config = config

        # Keywords that indicate simple tasks
        self.simple_keywords = {
            "click", "open", "go to", "navigate", "visit",
            "press", "tap", "select", "toggle"
        }

        # Keywords that indicate search/discovery tasks
        self.search_keywords = {
            "search", "find", "look for", "look up",
            "check", "verify", "see if"
        }

        # Keywords that indicate complex tasks
        self.complex_keywords = {
            "compare", "analyze", "summarize", "extract all",
            "download", "upload", "fill out", "complete form",
            "apply", "submit", "purchase", "order"
        }

    async def route(self, request: str, complexity: Complexity | None = None) -> str:
        """Route the request to the appropriate slot.

        Args:
            request: The user request
            complexity: Optional pre-determined complexity level

        Returns:
            "fast" or "planner"
        """
        if complexity is None:
            complexity = self.estimate_complexity(request)

        if complexity == "single":
            log.debug("Routing to fast slot: %s", request[:50])
            return "fast"
        else:
            log.debug("Routing to planner slot: %s", request[:50])
            return "planner"

    def estimate_complexity(self, request: str) -> Complexity:
        """Estimate the complexity of a request.

        Args:
            request: The user request

        Returns:
            Complexity level (single, multi, extended)
        """
        request_lower = request.lower()

        # Check for complex keywords first
        if any(keyword in request_lower for keyword in self.complex_keywords):
            return "extended"

        # Check for search keywords
        if any(keyword in request_lower for keyword in self.search_keywords):
            return "multi"

        # Check for simple keywords
        if any(keyword in request_lower for keyword in self.simple_keywords):
            return "single"

        # Default to multi if unclear
        return "multi"

    def get_slot_config(self, slot: str) -> dict:
        """Get configuration for a specific slot.

        Args:
            slot: "fast" or "planner"

        Returns:
            Configuration dictionary for the slot
        """
        if slot == "fast":
            return {
                "max_steps": 1,
                "timeout": 30,
                "use_planning": False,
                "model_temperature": 0,
            }
        else:  # planner
            return {
                "max_steps": 20,
                "timeout": 300,
                "use_planning": True,
                "model_temperature": 0.7,
            }