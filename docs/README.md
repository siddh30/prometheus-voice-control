# Docs index

| Folder | What is in it |
|---|---|
| `DESIGN.md`, `INSTALLATION.md` | Product principles and install steps (stay at the top: tests and the README read them). |
| `design/` | Browser-agent design, low-level design, LLM connection architecture, local model plan, evaluation set, the NOCA reference. |
| `hermes/` | Everything Hermes (the Spark coding agent) reads: `AGENTS.md` (start here), guidelines, engineering rules, ADK notes, and `HERMES_HANDOFF.md` (current open work). |
| `context/` | Grounded facts about the machines and the UI: `MAC_RUNTIME_CONTEXT.md` (mini), `MAC_OVER_SSH.md` (testing and deploying from the Spark), `MACBOOK_AIR.md` (the Air: changes and clean-up), `MAC_MINI.md` (what the mini must do after the Air's changes), `FRONTEND_WIDGET_CONTEXT.md`, `SCREENSHOTS.md`. |
| `status/` | `BUILD_PHASES.md` (the plan and its status) and phase completion records. |
| `domain-knowledge/` | Site playbooks injected into the agent (code reads this path). |
| `images/` | Screenshots and diagrams. |

Scripts: `scripts/deploy.sh` (release and rebuild on a Mac), `scripts/spark_tunnel.sh` (tunnel to the Spark: LAN at home, Tailscale away), `scripts/build_app.sh`, `scripts/export_context.sh`
(evidence for Hermes), `scripts/dev.sh` (tests, dev daemon).
