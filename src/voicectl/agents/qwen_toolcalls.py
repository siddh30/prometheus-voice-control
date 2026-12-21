"""Recover tool calls that Qwen writes as text.

Seen on the Air (2026-12-20, "open LinkedIn and get all the relevant positions"): Qwen answered
"I'll open LinkedIn and navigate to your profile...<tool_call><function=browser_click><parameter=index>19</parameter>
...</function></tool_call>" as plain text. The server's tool-call parser missed it, so ADK saw no tool call, took the
text as the final answer, ended the request after one step and showed the raw XML to the user.

QwenLiteLlm wraps ADK's LiteLlm: any <tool_call> block left in a reply's text becomes a real function call (so ADK runs
the tool and the turn carries on), and the text keeps only what was meant for the user. Both formats Qwen uses are
handled: the XML one (<function=name><parameter=key>value</parameter>) and the JSON one ({"name": ..., "arguments": ...}).
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any

from google.adk.models.lite_llm import LiteLlm
from google.genai import types

log = logging.getLogger("voicectl.agents.qwen_toolcalls")

BLOCK = re.compile(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", re.S)
FUNCTION = re.compile(r"<function=([\w.-]+)>(.*?)(?:</function>|$)", re.S)
PARAM = re.compile(r"<parameter=([\w.-]+)>\s*(.*?)\s*</parameter>", re.S)


def _value(raw: str) -> Any:
    raw = raw.strip()
    try:
        return json.loads(raw)                       # 19 -> 19, true -> True, "x" -> "x", {...} -> dict
    except (json.JSONDecodeError, ValueError):
        return raw


MARKUP = re.compile(r"</?tool_call>|<function=[\w.-]+>|</function>|<parameter=[\w.-]+>|</parameter>")


def parse_text_tool_calls(text: str) -> tuple[str, list[tuple[str, dict]]]:
    """Split text into (what is left for the user, [(tool name, args), ...]).

    Qwen's broken calls are not always well formed: the one that ended the LinkedIn request on 2026-12-20 had no
    opening <tool_call> and a stray </parameter> ("<function=browser_back>\n</parameter>\n</function>\n</tool_call>"),
    so <function=...> is looked for anywhere, not only inside <tool_call> blocks."""
    calls: list[tuple[str, dict]] = []
    for f in FUNCTION.finditer(text):
        calls.append((f.group(1), {k: _value(v) for k, v in PARAM.findall(f.group(2))}))
    for body in BLOCK.findall(text):
        if "<function=" in body:
            continue
        try:
            d = json.loads(body)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(d, dict) and d.get("name"):
            args = d.get("arguments", d.get("parameters", {}))
            if isinstance(args, str):
                args = _value(args)
            calls.append((str(d["name"]), args if isinstance(args, dict) else {}))
    if not calls:
        return text, calls
    rest = BLOCK.sub("", text)
    rest = FUNCTION.sub("", rest)
    return strip_markup(rest), calls


def strip_markup(text: str) -> str:
    """Tool-call markup must never reach the screen or the voice."""
    return re.sub(r"\n{3,}", "\n\n", MARKUP.sub("", text)).strip()


class QwenLiteLlm(LiteLlm):
    async def generate_content_async(self, llm_request, stream: bool = False):
        async for resp in super().generate_content_async(llm_request, stream):
            if not resp.partial:
                _recover(resp)
            yield resp


def _recover(resp) -> None:
    content = resp.content
    if not content or not content.parts:
        return
    if any(p.function_call for p in content.parts):
        # A reply that calls tools is a working step, not an answer: drop its words. Qwen narrates ("I'll open
        # LinkedIn and find relevant positions") before each call, and with that sentence in the history it copied it
        # word for word on every later step (8 times on 2026-12-20) until its output degraded into tool-call markup
        # written as text. The widget's "now doing" line and the checklist already show progress.
        content.parts = [p for p in content.parts if not p.text or p.thought]
        return
    parts: list[types.Part] = []
    found = False
    for p in content.parts:
        if p.text and ("<tool_call>" in p.text or "<function=" in p.text):
            rest, calls = parse_text_tool_calls(p.text)
            if calls:
                found = True
                if rest:
                    parts.append(types.Part(text=rest))
                for name, args in calls:
                    parts.append(types.Part(function_call=types.FunctionCall(name=name, args=args, id=f"recovered-{uuid.uuid4().hex[:12]}")))
                continue
        parts.append(p)
    if found:
        parts = [p for p in parts if not p.text]   # same as above: a working step carries no words
        log.warning("recovered %d tool call(s) Qwen wrote as text: %s", sum(1 for p in parts if p.function_call),
                    [p.function_call.name for p in parts if p.function_call])
        content.parts = parts
