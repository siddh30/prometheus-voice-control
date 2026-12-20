# Prometheus Voice Control - Installation Guide

## Prerequisites

- macOS (MacBook Air or Mac mini)
- Python 3.14+
- Node.js 18+
- uv (Python package manager)
- SSH access to Spark (`ssh spark` works)

## Installation Steps

### 1. Install uv (if not already installed)

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### 2. Clone the Repository

```bash
cd ~/projects/mini
git clone https://github.com/siddh30/prometheus-voice-control.git
cd prometheus-voice-control
```

### 3. Install Dependencies

Run the installation script:

```bash
./scripts/install_deps.sh
```

This will:
- Install all Python dependencies using `uv sync`
- Install Playwright MCP globally using npm
- Verify Node.js and npm are installed

### 4. Set Up the Spark Tunnel

vLLM on the Spark listens on its own `127.0.0.1:8000` only, so the Mac reaches it through an SSH tunnel. Install the
background tunnel once:

```bash
scripts/spark_tunnel.sh install   # runs now and at every login
scripts/spark_tunnel.sh status    # route in use, and whether the model answers
```

The app always calls `http://localhost:8000/v1`. The tunnel uses the `spark` entry in `~/.ssh/config`, whose `Match`
rules pick the LAN name when the Spark answers on the home Wi-Fi and the Tailscale name otherwise (sample in the
spark-launcher repo). Every 20 s it re-checks the route and reconnects when the network changes, including moving
back to the LAN when you get home. On the same Wi-Fi the two routes measured the same (~28 ms health check), because
Tailscale already goes direct over the LAN there.

### 5. Start Phoenix Telemetry

```bash
./scripts/phoenix.sh
```

Visit http://localhost:6006 to verify Phoenix is running.

### 6. Run Tests

Test the Phase 3 implementation:

```bash
uv run python scripts/test_phase3.py
```

## Development

### Using uv for Dependency Management

All dependencies are managed through `uv`. To add a new dependency:

```bash
uv add package-name
```

To sync dependencies after pulling changes:

```bash
uv sync
```

### Running the Application

```bash
uv run python -m voicectl.main
```

### Running Tests

```bash
uv run pytest
```

## Troubleshooting

### vLLM Connection Issues

If you can't connect to vLLM:

1. Check if Spark is running: `ssh spark 'curl http://localhost:8000/v1/models'`
2. Verify SSH tunnel: `curl http://localhost:8000/v1/models`
3. Check the tunnel: `scripts/spark_tunnel.sh status` (log: `~/Library/Logs/spark-tunnel.log`); reinstall with `scripts/spark_tunnel.sh install`

### Phoenix Not Starting

If Phoenix doesn't start:

1. Check if port 6006 is available: `lsof -i :6006`
2. Check Phoenix logs: `tail -f ~/.phoenix/phoenix.log`
3. Restart Phoenix: `pkill -f phoenix && ./scripts/phoenix.sh`

### MCP Browser Issues

If MCP browser doesn't work:

1. Verify Playwright MCP is installed: `npm list -g @playwright/mcp`
2. Reinstall if needed: `npm install -g @playwright/mcp`
3. Check Chrome profile exists: `ls ~/Library/Application\ Support/Google/Chrome/Prometheus/`

## Architecture

- **Mac**: Runs the browser agent, Playwright, and Phoenix
- **Spark**: Runs vLLM (Qwen4-35B-A3B model), vector DB, and learnings DB
- **Connection**: SSH tunnel from Mac to Spark for model API access

## Next Steps

After installation, you can:
1. Test the browser agent with simple tasks
2. Explore the Phase 4 implementation (core browser agent features)
3. Set up the evaluation framework (Phase 5)