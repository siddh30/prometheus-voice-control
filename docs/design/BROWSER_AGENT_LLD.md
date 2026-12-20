# Prometheus Browser Agent: Low-Level Design (LLD)

**Status:** Implementation details for the browser agent.
**Parent document:** `docs/design/BROWSER_AGENT_DESIGN.md` (High-Level Design)
**Framework:** Google ADK (Agent Development Kit)

## Overview

This document details the implementation of the browser agent using Google ADK, LiteLLM for routing to vLLM + Qwen4-35B-A3B, and MCP browser integration via Playwright.

## Architecture

```
Prometheus (macOS)
  ↓
Google ADK (agent loop)
  ↓
LiteLLM (routing)
  ↓
vLLM (http://localhost:8000/v1 via SSH tunnel)
  ↓
Qwen4-35B-A3B (DGX Spark)
  ↓
MCP Browser Integration (Playwright)
  ↓
Chrome (logged-in profile)
```

## Dependencies

### Python packages (on Mac):
```
google-adk>=0.1.0
litellm>=1.0.0
playwright>=1.40.0
mcp>=0.1.0
arize-phoenix-otel>=0.17.0
opentelemetry-sdk>=1.20.0
opentelemetry-exporter-otlp-proto-http>=1.20.0
```

### External tools:
- **vLLM** on Spark (already running)
- **Playwright MCP server** for browser automation
- **Chrome** with dedicated Prometheus profile

## Configuration

### `config.yaml` additions:

```yaml
agent:
  framework: google_adk
  
  # Google ADK configuration
  adk:
    model: openai/qwen4-35b-a3b  # LiteLLM routing
    temperature: 0
    max_tokens: 4096
    thinking: off
  
  # LiteLLM configuration
  litellm:
    api_base: http://localhost:8000/v1
    api_key: not-needed  # vLLM doesn't require a key
  
  # MCP browser integration
  mcp:
    browser: playwright
    profile: prometheus  # Dedicated Chrome profile
    headless: false  # Use real Chrome
  
  # Two-slot design
  slots:
    planner:
      model: openai/qwen4-35b-a3b
      endpoint: http://localhost:8000/v1
      thinking: off
      vision: true
    fast:
      model: openai/qwen4-35b-a3b
      endpoint: http://localhost:8000/v1
      thinking: off
      vision: false
```

## Implementation

### 1. Google ADK Agent Setup

**File:** `src/voicectl/agents/google_adk_agent.py`

```python
from google.adk import Agent
from google.adk.tools import Toolset
from google.adk.tools.mcp_toolset import McpToolset
from google.adk.models import LiteLlm

class PrometheusBrowserAgent:
    """Browser agent using Google ADK with MCP browser integration."""
    
    def __init__(self, config):
        self.config = config
        
        # Set up LiteLLM routing to vLLM
        self.model = LiteLlm(
            model=config["agent"]["adk"]["model"],
            api_base=config["agent"]["litellm"]["api_base"],
            api_key=config["agent"]["litellm"]["api_key"],
            temperature=config["agent"]["adk"]["temperature"],
            max_tokens=config["agent"]["adk"]["max_tokens"],
        )
        
        # Set up MCP browser toolset (Playwright)
        self.browser_toolset = McpToolset(
            name="browser",
            server_config={
                "command": "npx",
                "args": ["@playwright/mcp@latest"],
                "env": {
                    "PLAYWRIGHT_BROWSER": "chromium",
                    "PLAYWRIGHT_HEADLESS": "false",
                }
            }
        )
        
        # Create agent
        self.agent = Agent(
            name="prometheus_browser_agent",
            model=self.model,
            tools=[self.browser_toolset],
            instruction="You are a browser agent. Navigate, click, type, and extract data from web pages."
        )
    
    async def run(self, task: str) -> str:
        """Run the browser agent on a task."""
        result = await self.agent.run_async(task)
        return result
```

### 2. LiteLLM Configuration

**File:** `config/litellm_config.yaml`

```yaml
model_list:
  - model_name: qwen4-35b-a3b
    litellm_params:
      model: openai/qwen4-35b-a3b
      api_base: http://localhost:8000/v1
      api_key: not-needed
      temperature: 0
      max_tokens: 4096

router_settings:
  routing_strategy: simple-shuffle
  num_retries: 3
  retry_after: 5
```

### 3. MCP Browser Integration

**File:** `src/voicectl/agents/mcp_browser.py`

```python
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

class MCPBrowserClient:
    """Client for MCP browser automation via Playwright."""
    
    def __init__(self):
        self.server_params = StdioServerParameters(
            command="npx",
            args=["@playwright/mcp@latest"],
            env={
                "PLAYWRIGHT_BROWSER": "chromium",
                "PLAYWRIGHT_HEADLESS": "false",
            }
        )
        self.session = None
    
    async def connect(self):
        """Connect to MCP browser server."""
        self._stdio = stdio_client(self.server_params)
        read, write = await self._stdio.__aenter__()
        self.session = ClientSession(read, write)
        await self.session.__aenter__()
        await self.session.initialize()
    
    async def navigate(self, url: str):
        """Navigate to a URL."""
        result = await self.session.call_tool("browser_navigate", {"url": url})
        return result
    
    async def click(self, selector: str):
        """Click an element."""
        result = await self.session.call_tool("browser_click", {"selector": selector})
        return result
    
    async def type_text(self, selector: str, text: str):
        """Type text into an element."""
        result = await self.session.call_tool("browser_type", {
            "selector": selector,
            "text": text
        })
        return result
    
    async def screenshot(self):
        """Take a screenshot."""
        result = await self.session.call_tool("browser_screenshot", {})
        return result
    
    async def close(self):
        """Close the connection."""
        if self.session:
            await self.session.__aexit__(None, None, None)
        await self._stdio.__aexit__(None, None, None)
```

### 4. Two-Slot Routing

**File:** `src/voicectl/agents/slot_router.py`

```python
class SlotRouter:
    """Routes requests to planner or fast slot based on complexity."""
    
    def __init__(self, config):
        self.config = config
        self.planner_model = config["agent"]["slots"]["planner"]["model"]
        self.fast_model = config["agent"]["slots"]["fast"]["model"]
    
    async def route(self, request: str, complexity: str) -> str:
        """Route request to appropriate slot."""
        if complexity == "complex":
            return await self._call_planner(request)
        else:
            return await self._call_fast(request)
    
    async def _call_planner(self, request: str) -> str:
        """Call planner slot."""
        # Use planner model
        pass
    
    async def _call_fast(self, request: str) -> str:
        """Call fast slot."""
        # Use fast model
        pass
```

### 5. Screenshot Fallback

**File:** `src/voicectl/agents/screenshot_fallback.py`

```python
class ScreenshotFallback:
    """Handles screenshot fallback when text-based reading fails."""
    
    def __init__(self, planner_model):
        self.planner_model = planner_model
    
    async def handle_failure(self, page_url: str, error: str) -> str:
        """Take screenshot and ask planner to alter plan."""
        # Take screenshot
        screenshot = await self._take_screenshot(page_url)
        
        # Ask planner what to do
        prompt = f"""
        The page at {page_url} failed with error: {error}
        
        Screenshot: {screenshot}
        
        What do you see on this page? How should we adjust the plan?
        """
        
        result = await self.planner_model.generate(prompt)
        return result
    
    async def _take_screenshot(self, url: str) -> str:
        """Take screenshot using Playwright."""
        # Use MCP browser to take screenshot
        pass
```

### 6. Integration with Existing Prometheus

**File:** `src/voicectl/agents/runner.py` (modify existing)

```python
from voicectl.agents.google_adk_agent import PrometheusBrowserAgent
from voicectl.agents.slot_router import SlotRouter

class AgentRunner:
    """Main agent runner that integrates Google ADK."""
    
    def __init__(self, config):
        self.config = config
        self.browser_agent = PrometheusBrowserAgent(config)
        self.slot_router = SlotRouter(config)
    
    async def run_browser_task(self, task: str, complexity: str) -> str:
        """Run a browser task using Google ADK."""
        # Route to appropriate slot
        slot_response = await self.slot_router.route(task, complexity)
        
        # Run browser agent
        result = await self.browser_agent.run(task)
        
        return result
```

## Telemetry Integration

### Phoenix (Arize) setup:

**File:** `src/voicectl/telemetry/phoenix_tracer.py`

```python
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

def setup_phoenix_tracing():
    """Set up Phoenix tracing for Google ADK."""
    trace.set_tracer_provider(TracerProvider())
    
    otlp_exporter = OTLPSpanExporter(
        endpoint="http://localhost:6006/v1/traces"
    )
    
    span_processor = BatchSpanProcessor(otlp_exporter)
    trace.get_tracer_provider().add_span_processor(span_processor)
```

## Testing

### 1. Test Google ADK + LiteLLM + vLLM:

```bash
# Start vLLM on Spark
ssh spark 'cd ~/llm/Qwen4-35B-Single-DGX-Spark && ./start.sh'

# Create SSH tunnel
ssh -N -L 8000:127.0.0.1:8000 spark &

# Test LiteLLM
python -c "
import litellm
response = litellm.completion(
    model='openai/qwen4-35b-a3b',
    messages=[{'role': 'user', 'content': 'Hello'}],
    api_base='http://localhost:8000/v1',
    api_key='not-needed'
)
print(response.choices[0].message.content)
"
```

### 2. Test MCP Browser Integration:

```bash
# Install Playwright MCP
npx @playwright/mcp@latest

# Test connection
python -c "
import asyncio
from voicectl.agents.mcp_browser import MCPBrowserClient

async def test():
    client = MCPBrowserClient()
    await client.connect()
    result = await client.navigate('https://example.com')
    print(result)
    await client.close()

asyncio.run(test())
"
```

### 3. Test Full Agent:

```bash
# Run agent on a simple task
python -c "
import asyncio
from voicectl.agents.google_adk_agent import PrometheusBrowserAgent

async def test():
    agent = PrometheusBrowserAgent(config)
    result = await agent.run('Navigate to example.com and extract the title')
    print(result)

asyncio.run(test())
"
```

## Deployment

### 1. Install dependencies on Mac:

```bash
pip install google-adk litellm playwright mcp arize-phoenix-otel opentelemetry-sdk opentelemetry-exporter-otlp-proto-http
```

### 2. Install Playwright MCP:

```bash
npm install -g @playwright/mcp
```

### 3. Set up dedicated Chrome profile:

```bash
# Create profile directory
mkdir -p ~/Library/Application\ Support/Google/Chrome/Prometheus

# Launch Chrome with profile
open -a "Google Chrome" --args --user-data-dir="$HOME/Library/Application Support/Google/Chrome/Prometheus"
```

### 4. Configure SSH tunnel:

```bash
# Add to ~/.zshrc or create a launch agent
ssh -N -L 8000:127.0.0.1:8000 spark &
```

## Monitoring

### Phoenix dashboard:

```bash
# Start Phoenix
cd ~/projects/mini/prometheus-voice-control
./scripts/phoenix.sh

# View dashboard
open http://localhost:6006
```

### ADK web debugging:

```bash
# Start ADK web UI
adk web

# View agent traces
open http://localhost:8000
```

## Next Steps

1. **Install Google ADK** on Mac
2. **Set up LiteLLM** configuration
3. **Configure MCP browser integration**
4. **Test Qwen4 tool-calling format** with ADK
5. **Set up `adk web`** for debugging
6. **Integrate with existing Phoenix telemetry**
7. **Create dedicated Chrome profile**
8. **Set up SSH tunnel** automation
9. **Test full agent** on simple tasks
10. **Run evaluation set** (20-30 tasks)

## Open Questions

1. **Does Qwen4 tool-calling format parse cleanly with ADK?** (Need to test)
2. **What's the best MCP browser server for Prometheus?** (Playwright MCP vs Browserless)
3. **How to handle Chrome 136's remote debugging limit?** (Dedicated profile vs DevTools backend)
4. **What's the optimal step budget for different complexity levels?** (Need evaluation data)
5. **How to integrate with existing `claude-agent-sdk` loop?** (Replace vs parallel)

## References

- [Google ADK Documentation](https://google.github.io/adk/)
- [LiteLLM Documentation](https://docs.litellm.ai/)
- [MCP Browser Integration](https://github.com/microsoft/playwright-mcp)
- [Phoenix Telemetry](https://phoenix.arize.com/)