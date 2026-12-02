# Proviso

**Proviso proves when it's safe to stop asking the model.**

AI agents in production solve the same few kinds of requests thousands of times a day, and they
reason from scratch every time: several LLM calls, seconds of latency, real cost, and different
answers on identical inputs. Proviso watches an agent work, compiles its repeated behaviour into
small deterministic programs, and lets those programs run **only where a solver has proved they
follow your written policy**. Everywhere else, the original agent takes over, and it never leaves
half-finished side effects behind.

> Status: Zyrelyx Global AI Hackathon build, Dec 2026. Day 1 of 5: the agent, tools, and gateway.

## How it works (target architecture)

1. **Record.** A reference LLM agent handles customer requests for a demo store using 8 typed
   tools. Each tool is tagged `read`, `write`, or `irreversible`. Every run is saved as a trace.
2. **Compile.** Repeated request shapes are turned into small programs in a restricted,
   loop-free subset of Python.
3. **Prove.** A symbolic executor walks every path through a program, and Z3 checks each path
   against the policy spec. A failed check produces a concrete counterexample, which goes back to
   the code generator.
4. **Run safely.** Compiled skills run in an AST interpreter (model-written code is never
   `exec`'d). Writes are buffered, checked against invariants, then committed in one step.
   Irreversible actions go to an outbox.
5. **Fall back.** Anything outside the proven region goes back to the LLM agent.

## Repository layout

```
apps/api/src/proviso/
  core/    domain types (Task, Trace, steps) and the error hierarchy
  world/   demo store: models, effects, transactional store, seed data, 8 tools, policy
  llm/     gateway: providers, record/replay, rate limits, circuit breaker, fallback
  agent/   the reference LLM agent and trace storage
  cli.py   developer CLI
```

## Quickstart

```bash
cd apps/api
uv sync
cp .env.example .env          # add at least one free-tier key
uv run pytest                 # offline; no keys needed
uv run proviso world --seed 7
uv run proviso run --as C001 "Order O1001 arrived damaged, I want a refund"
uv run proviso providers      # keys, limits, and today's usage
```

## Engineering notes

- **Free-tier aware.** Every model call is recorded and replayed, so the same call is never paid
  for twice. Tests and CI run fully offline. Per-model RPM and daily budgets are enforced
  client-side. A 429 with a long `Retry-After` moves to a fallback model instead of blocking.
- **One mutation path.** The world only changes through typed effects. Integrity rules are checked
  before anything is modified, so a rejected change leaves no trace.
- **Untrusted input is fenced.** Customer text is wrapped and cannot close its own fence; the
  requester's identity comes from authentication, never from the model.

## Disclosure

Built during the Zyrelyx sprint (Dec 1-7, 2026) with AI coding assistance (Claude Code).
Runtime models: free-tier models from Google Gemini and Groq (configurable).
Open-source dependencies are listed in `apps/api/pyproject.toml`.
