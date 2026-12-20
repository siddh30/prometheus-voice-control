# NOCA reference: design notes for Prometheus

Source: https://github.com/NVIDIA/NOCA (Apache 2.0, NVIDIA research toolkit,
experimental). Read from `docs/architecture.md` and `agent/docs/architecture.md`
(Dec 2026). This is a reference for ideas, not a dependency. NOCA drives whole
VMs and desktops; Prometheus is a voice-controlled Mac app with its own browser
agent.

## 1. System layout

```mermaid
flowchart LR
    Op([Operator / harness]) --> CLI[noca CLI - Go]
    CLI -->|provisions| VM[(Target VM<br>computer :8000<br>browser :8001<br>terminal :8002)]
    CLI -->|creates + verifies image| SB

    subgraph SB[OpenShell sandbox - isolated]
        Agent[noca-agent - Python]
    end

    Agent -->|HTTPS tool calls| VM
    Agent -->|model alias only| Router[Model Router :8090]
    Router -->|holds provider keys| Models[[Model providers]]
    Router -.->|optional input check| Guard[NeMo Guardrails]
    Agent <--> Store[(SQLite store<br>events, plans, results)]
    Op -->|logs, respond, stop| Store
```

The agent runs in a sandbox with no provider credentials. It reaches the model
only through the router, which holds the keys, and controls the target only
through three HTTPS services. The operator inspects everything through the saved
events.

## 2. How the agent runs a task

```mermaid
flowchart TD
    Q([Request]) --> P[Planner<br>proposes typed plan]
    P --> V{Orchestrator validates<br>no cycles, known refs}
    V -->|invalid| P
    V -->|ok| R[Run steps whose<br>dependencies are done]
    R --> E[Executor: one step,<br>one profile's tools only]
    E --> A{Changes the target?}
    A -->|read-only| ACT[Act]
    A -->|writes, commands,<br>any browser call| AP[Pause task, save request]
    AP -->|respond: approve exact action| ACT
    AP -->|deny| E
    ACT --> EV[(Record result + evidence)]
    EV --> R
    EV -->|failure or surprise| RP[Replan: new plan replaces old<br>only once valid]
    RP --> V
    EV -->|all steps done| AS[Assessor, no tools<br>judges evidence per requirement]
    AS -->|every requirement supported| OK([succeeded])
    AS -->|gaps| RP
```

## 3. Key ideas

- **Models propose, the orchestrator decides.** Plans, step results and "done"
  are proposals. Only the orchestrator moves task state; the store rejects
  illegal transitions. A model never marks a task complete.
- **Planner separate from executors.** An executor runs one step with only that
  profile's tools (`computer_use`, `browser_use`, `terminal_use`).
- **Approval is a saved pause.** The task stops, the request is persisted
  (survives a crash), and an approval covers only the exact action and
  arguments proposed. A denied or out-of-date approval authorizes nothing else.
- **Done requires evidence.** `succeeded` only if every step succeeded, no
  outcome is unknown, and each requirement is backed by cited evidence. The
  assessor has no tools; it judges evidence recorded by verification steps.
  The orchestrator checks the cited evidence exists.
- **Safe replanning.** The old plan stays active until a valid replacement
  exists; verified work is reused.
- **Skills** are folders with a `SKILL.md` and an optional "Verification"
  section the assessor receives.

## 4. Mapping to Prometheus

| NOCA | Prometheus today | Gap |
|---|---|---|
| Orchestrator owns state | `plan` tool runs steps directly | no single owner; approval lives in wrappers |
| One approval path, exact-action scope | `_check_approval`, per-element denial key | key collisions, `submit` bypass (Phase 6 specs) |
| Assessor checks each requirement against evidence | per-step `expect` text | no whole-task check |
| Replan with a validated plan | fallback ladder, not wired | Phase 6 xfail specs |
| Credentials kept out of the agent | local model endpoint, hard-coded | low risk locally |

## 5. Suggested follow-up (Phase 7, not Phase 6)

1. Route every approval through the single step callback (no wrapper-only paths).
2. Add a final assessor call after a plan runs: for the request, answer
   satisfied / unmet / unknown per requirement, citing page evidence.
3. Consider planner and executor on different reasoning efforts.
