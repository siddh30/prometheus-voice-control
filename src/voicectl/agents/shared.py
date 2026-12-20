from __future__ import annotations

from voicectl.agents.runner import AgentRunner
from voicectl.agents.google_adk_agent import PrometheusBrowserAgent
from voicectl.api import Control, RequestBroker
from voicectl.agents.screen import Screen, ScreenLink
from voicectl.core.memory import shared_memory
from voicectl.modes.base import ModeContext


def runner_for(ctx: ModeContext, prompt_name: str = "agent_prompt.txt") -> AgentRunner | PrometheusBrowserAgent:
    """One agent runner per daemon, shared by every mode that can run agent tasks (one browser, one session).

    Selects the backend via config: agent.backend = "claude" (default) | "adk".
    """
    if "agent_runner" not in ctx.shared:
        control = ctx.shared.setdefault("control", Control(ctx.bus))        # the daemon's one command dispatcher
        broker = ctx.shared.setdefault("requests", RequestBroker(ctx.bus))
        memory = shared_memory(ctx.shared)

        backend = ctx.config.get("agent.backend", "claude")
        if backend == "adk":
            runner = PrometheusBrowserAgent(ctx.config, ctx.bus, memory)
        else:
            runner = AgentRunner(ctx.config, ctx.bus, memory, screen=Screen(ScreenLink(broker)), prompt_name=prompt_name)

        ctx.shared["agent_runner"] = runner
        control.on("input_result", broker.resolve)                          # the app's answer to a screenshot / click / key request
        control.on("approval", lambda cmd: runner.respond_approval(cmd["approved"]))
        control.start()
    return ctx.shared["agent_runner"]
