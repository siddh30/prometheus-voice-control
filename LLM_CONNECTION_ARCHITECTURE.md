# LLM Connection Architecture: Local vs Cloud

**Status:** Design proposal. No code yet.
**Context:** Prometheus currently uses Claude (Anthropic SDK). We want to add support for a local Qwen4-35B-A3B model served by vLLM on a DGX Spark, while keeping Claude as an option. This document explains how to modularize the connection layer so users can choose between local (Spark) or cloud (Claude), and how to set up each path.

## The two paths

### Path 1: Local model on DGX Spark (via SSH tunnel)
**For users who have a DGX Spark (or any machine running vLLM).**

- **LLM server:** vLLM serving Qwen4-35B-A3B (or any OpenAI-compatible model)
- **Network:** SSH tunnel from Mac to Spark (Mac's `localhost:8000` → Spark's `localhost:8000`)
- **Endpoint:** `http://localhost:8000/v1` (OpenAI-compatible API)
- **No API key needed** (vLLM doesn't require one by default)
- **Privacy:** All data stays on your local network. Nothing goes to a cloud service.

**Setup steps:**
1. Run vLLM on the Spark (see `~/llm/Qwen4-35B-Single-DGX-Spark/` for the setup script)
2. From your Mac, create an SSH tunnel: `ssh -N -L 8000:127.0.0.1:8000 <spark-host>`
3. In Prometheus config: `llm.provider: local`
4. Prometheus calls `http://localhost:8000/v1` (the tunnel forwards to the Spark)

**Pros:**
- Private (no data leaves your network)
- Fast (no network latency to a cloud service)
- Free (no API costs)
- Works offline (once the model is loaded)

**Cons:**
- Requires a machine with enough VRAM (121 GiB for Qwen4-35B, or less for smaller models)
- Requires SSH tunnel setup
- Model loading takes time (30s-2min depending on model size)

### Path 2: Cloud Claude (current setup)
**For users who don't have a local model or want to use Claude.**

- **LLM server:** Anthropic Claude API (cloud)
- **Network:** Direct HTTPS connection to Anthropic's API
- **Endpoint:** `https://api.anthropic.com` (handled by the Anthropic SDK)
- **API key required:** `ANTHROPIC_API_KEY` environment variable
- **Privacy:** Data leaves your network and goes to Anthropic's servers

**Setup steps:**
1. Get an API key from Anthropic
2. Set `ANTHROPIC_API_KEY` environment variable
3. In Prometheus config: `llm.provider: anthropic` (default)
4. Prometheus uses the Anthropic SDK (current `AnthropicLLM` class)

**Pros:**
- No local hardware required
- No tunnel setup
- Fast inference (Anthropic's servers are optimized)
- Access to the latest Claude models (sonnet, opus, etc.)

**Cons:**
- Data leaves your network (privacy concern for some users)
- API costs (per-token pricing)
- Requires internet connection
- Dependency on Anthropic's service availability

## Modularizing the connection layer

### Current architecture
```
src/voicectl/llm/
├── __init__.py          # LLM Protocol + set_llm() hook
├── anthropic.py         # AnthropicLLM (Claude via Anthropic SDK)
└── openai_compat.py     # (TO BE CREATED) OpenAICompatibleLLM (Qwen via OpenAI SDK)
```

**How it works:**
- The rest of the code uses the `LLM` Protocol (never touches a specific SDK)
- `set_llm(llm)` swaps the implementation at runtime
- Config decides which implementation to use: `llm.provider: local | anthropic`

### The LLM Protocol
```python
class LLM(Protocol):
    def text(self, *, model: str, prompt: str, max_tokens: int, system: str | None = None) -> str:
        """One short completion."""
    
    def tool_calls(self, *, model: str, messages: list[dict], tools: list[dict], tool_choice: dict,
                   max_tokens: int, system: str | None = None) -> list[ToolCall]:
        """The tools the model chose to call."""
    
    def stream(self, *, model: str, messages: list[dict], max_tokens: int, system: str | None = None) -> AsyncIterator[str]:
        """The reply as it is written, piece by piece."""
```

### Implementation 1: AnthropicLLM (cloud Claude)
**File:** `src/voicectl/llm/anthropic.py` (already exists)

```python
class AnthropicLLM:
    def __init__(self) -> None:
        from anthropic import Anthropic
        self._client = Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))
    
    def text(self, *, model: str, prompt: str, max_tokens: int, system: str | None = None) -> str:
        r = self._client.messages.create(model=model, max_tokens=max_tokens, messages=[{"role": "user", "content": prompt}])
        return "".join(b.text for b in r.content if b.type == "text").strip()
    
    def tool_calls(self, *, model: str, messages: list[dict], tools: list[dict], tool_choice: dict,
                   max_tokens: int, system: str | None = None) -> list[ToolCall]:
        r = self._client.messages.create(model=model, max_tokens=max_tokens, tools=tools, tool_choice=tool_choice, messages=messages)
        return [ToolCall(b.name, dict(b.input)) for b in r.content if b.type == "tool_use"]
    
    async def stream(self, *, model: str, messages: list[dict], max_tokens: int, system: str | None = None) -> AsyncIterator[str]:
        async with self._client.messages.stream(model=model, max_tokens=max_tokens, messages=messages) as s:
            async for piece in s.text_stream:
                yield piece
```

### Implementation 2: OpenAICompatibleLLM (local Qwen via vLLM)
**File:** `src/voicectl/llm/openai_compat.py` (to be created)

```python
class OpenAICompatibleLLM:
    def __init__(self, base_url: str = "http://localhost:8000/v1") -> None:
        from openai import OpenAI
        self._client = OpenAI(base_url=base_url, api_key="not-needed")  # vLLM doesn't require a key
    
    def text(self, *, model: str, prompt: str, max_tokens: int, system: str | None = None) -> str:
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": prompt})
        r = self._client.chat.completions.create(model=model, messages=messages, max_tokens=max_tokens)
        return r.choices[0].message.content.strip()
    
    def tool_calls(self, *, model: str, messages: list[dict], tools: list[dict], tool_choice: dict,
                   max_tokens: int, system: str | None = None) -> list[ToolCall]:
        all_messages = ([{"role": "system", "content": system}] if system else []) + messages
        r = self._client.chat.completions.create(model=model, messages=all_messages, tools=tools, tool_choice=tool_choice, max_tokens=max_tokens)
        tool_calls = r.choices[0].message.tool_calls or []
        return [ToolCall(tc.function.name, json.loads(tc.function.arguments)) for tc in tool_calls]
    
    async def stream(self, *, model: str, messages: list[dict], max_tokens: int, system: str | None = None) -> AsyncIterator[str]:
        all_messages = ([{"role": "system", "content": system}] if system else []) + messages
        stream = self._client.chat.completions.create(model=model, messages=all_messages, max_tokens=max_tokens, stream=True)
        for chunk in stream:
            if chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content
```

### Config-driven selection
**File:** `config.yaml`
```yaml
llm:
  provider: local  # local (Qwen on Spark) | anthropic (Claude cloud)
  local:
    base_url: http://localhost:8000/v1  # SSH tunnel endpoint
    model: Qwen4-35B-A3B  # or whatever model vLLM is serving
  anthropic:
    model: claude-sonnet-4-6  # or claude-haiku-4-5
```

**File:** `src/voicectl/daemon.py` (or wherever the LLM is initialized)
```python
from voicectl.llm import set_llm, current
from voicectl.llm.anthropic import AnthropicLLM
from voicectl.llm.openai_compat import OpenAICompatibleLLM

def init_llm(config):
    provider = config.get("llm", {}).get("provider", "anthropic")
    if provider == "local":
        local_config = config["llm"]["local"]
        set_llm(OpenAICompatibleLLM(base_url=local_config["base_url"]))
    else:
        set_llm(AnthropicLLM())
```

## Setup guide for users

### For local model (Spark):
1. **Set up vLLM on the Spark:**
   - Clone the repo: `git clone <your-repo> ~/llm/Qwen4-35B-Single-DGX-Spark`
   - Run the setup script: `cd ~/llm/Qwen4-35B-Single-DGX-Spark && ./setup.sh`
   - Start the server: `./start.sh` (or `vllm serve Qwen/Qwen4-35B-A3B ...`)
2. **Create an SSH tunnel from your Mac:**
   - `ssh -N -L 8000:127.0.0.1:8000 <user>@<spark-ip>`
   - Keep this terminal open (or use `autossh` for a persistent tunnel)
3. **Configure Prometheus:**
   - In `config.yaml`: `llm.provider: local`
   - Set `llm.local.base_url: http://localhost:8000/v1`
   - Set `llm.local.model: Qwen4-35B-A3B` (or your model name)
4. **Test:**
   - `curl http://localhost:8000/v1/models` (should list your model)
   - Start Prometheus and ask it a question

### For cloud Claude:
1. **Get an API key:**
   - Sign up at https://console.anthropic.com/
   - Copy your API key
2. **Set the environment variable:**
   - `export ANTHROPIC_API_KEY=***
   - Add this to your `~/.zshrc` or `~/.bashrc` to make it permanent
3. **Configure Prometheus:**
   - In `config.yaml`: `llm.provider: anthropic` (or leave it out, it's the default)
   - Set `llm.anthropic.model: claude-sonnet-4-6`
4. **Test:**
   - Start Prometheus and ask it a question

## Tool-call reliability gate

**Before switching to local Qwen, test tool-call reliability:**
1. Run the existing test: `cd ~/llm/Qwen4-35B-Single-DGX-Spark && python tools/check.py tool_call`
2. If Qwen passes (correctly calls tools), proceed with the switch
3. If Qwen fails, stick with Claude or try a different model

**The test:**
- Asks the model to call a calculator tool
- Checks if the tool call is parsed correctly
- Measures success rate over multiple runs

**If Qwen fails:**
- Try a different model (e.g., Llama-3.1-70B, Mistral-Large)
- Or stick with Claude (cloud) until a better local model is available

## Privacy considerations

**Local model (Spark):**
- All data stays on your local network
- No data leaves your control
- No API costs
- Works offline (once the model is loaded)

**Cloud Claude:**
- Data leaves your network and goes to Anthropic's servers
- Subject to Anthropic's privacy policy
- API costs (per-token pricing)
- Requires internet connection

**Recommendation:**
- If privacy is important, use the local model
- If you need the latest Claude models or don't have hardware, use cloud Claude
- Both paths are supported, and you can switch between them via config

## Future improvements

1. **Automatic fallback:** If the local model fails (e.g., vLLM crashes), automatically fall back to Claude
2. **Model hot-swapping:** Load multiple models and switch between them based on the task
3. **Local STT:** Use `faster_whisper` for offline speech-to-text (already exists in the codebase)
4. **Local TTS:** Use a local TTS engine instead of Edge (already exists in the codebase)

## Open questions

1. **Should we auto-detect the SSH tunnel?** (e.g., check if `localhost:8000` is reachable, and if not, suggest setting up the tunnel)
2. **Should we support multiple local models?** (e.g., load Qwen for agent tasks and a smaller model for quick chat)
3. **Should we add a fallback to Claude if the local model fails?** (e.g., if vLLM crashes or times out)
4. **Should we document the setup for other local models?** (e.g., Llama, Mistral, etc.)