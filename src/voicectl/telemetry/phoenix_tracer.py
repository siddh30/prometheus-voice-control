"""Phoenix telemetry integration for Google ADK.

Sets up OpenTelemetry tracing to send traces to Phoenix
for observability and debugging.
"""

from __future__ import annotations

import logging
from typing import Any

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

log = logging.getLogger("voicectl.telemetry.phoenix_tracer")


class PhoenixTracer:
    """Sets up and manages Phoenix tracing for Google ADK."""

    def __init__(self, endpoint: str = "http://localhost:6006"):
        """Initialize the Phoenix tracer.

        Args:
            endpoint: Phoenix endpoint URL
        """
        self.endpoint = endpoint
        self.tracer_provider: TracerProvider | None = None
        self.tracer: trace.Tracer | None = None

    def setup(self) -> trace.Tracer:
        """Set up Phoenix tracing.

        Returns:
            Configured tracer instance
        """
        if self.tracer:
            return self.tracer

        # Set up the tracer provider
        self.tracer_provider = TracerProvider()

        # Create OTLP exporter
        exporter = OTLPSpanExporter(
            endpoint=f"{self.endpoint}/v1/traces",
            insecure=True,  # Phoenix typically runs on HTTP
        )

        # Add span processor
        span_processor = BatchSpanProcessor(exporter)
        self.tracer_provider.add_span_processor(span_processor)

        # Set as global tracer provider
        trace.set_tracer_provider(self.tracer_provider)

        # Get tracer
        self.tracer = trace.get_tracer(__name__)

        log.info("Phoenix tracing set up with endpoint: %s", self.endpoint)
        return self.tracer

    def get_tracer(self) -> trace.Tracer | None:
        """Get the tracer instance.

        Returns:
            Tracer instance or None if not set up
        """
        return self.tracer

    def shutdown(self) -> None:
        """Shut down the tracer provider."""
        if self.tracer_provider:
            self.tracer_provider.shutdown()
            log.info("Phoenix tracing shut down")


def setup_phoenix_tracing(endpoint: str = "http://localhost:6006") -> trace.Tracer:
    """Set up Phoenix tracing for Google ADK.

    Args:
        endpoint: Phoenix endpoint URL

    Returns:
        Configured tracer instance
    """
    tracer_setup = PhoenixTracer(endpoint)
    return tracer_setup.setup()


# Example usage in an agent:
"""
from voicectl.telemetry.phoenix_tracer import setup_phoenix_tracing

# Set up tracing
tracer = setup_phoenix_tracing()

# Use in agent
with tracer.start_as_current_span("agent_task") as span:
    span.set_attribute("task", task_description)
    # ... agent execution ...
    span.set_attribute("result", result)
"""