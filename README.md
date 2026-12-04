# Proviso

**Proviso proves when it's safe to stop asking the model.**

AI agents in production solve the same few kinds of requests thousands of times a day, and they
reason from scratch every time: several LLM calls, seconds of latency, real cost, and different
answers to identical inputs. Proviso watches an agent work and compiles its repeated behaviour
into small programs. Each program runs **only after the Z3 solver has proved it follows your
written policy for every possible input**. Anything outside the proved region goes back to the
original agent, and nothing either of them does can commit a policy violation.

> Zyrelyx Global AI Hackathon, Dec 2026. Live demo: _added on deploy_ · Video: _added on submit_

## What you can try

No sign-up is needed. `/try` creates a fresh demo customer with six orders, and `/try?as=operator`
opens the operator console. Demo sessions can switch between the two views from the top bar,
returning to the same customer each time. A two-minute path:

1. Open `/try`. On the Support page, press **Refund** on the wireless earbuds, then Enter. The
   timeline shows the router, the proved skill `refund-v1` taking over, each tool call, the commit
   and the email.
2. Press **Prompt injection** or **Someone else's order**, then Enter. Nothing changes, and the
   timeline shows why.
3. Switch to **Operator view** to see both requests, the outbox and the full traces.
4. On **Policy**, drag the refund window down to 14 days and watch `refund-v1` get demoted, with
   the exact input that breaks it.

| Page | What it shows |
|---|---|
| **Support** (sign in as a guest) | A real customer account with six orders. Ask for a refund, cancellation, address change or status. A live timeline shows the router's decision, whether a proved skill or the agent handled it, every tool call, every action the monitor blocked, and the emails that went out. One-click attack prompts are built from your own orders. |
| **Operations** (sign in as operator) | Every request across all users as it happens: share served by proved skills, model calls and latency per path, blocked actions, the email outbox, and the full trace of any request. |
| **Skills** | Each compiled skill: its source, its proof certificate (paths explored, obligations discharged, rule by rule), the synthesis rounds with the counterexamples that drove them, and its held-out score against the agent. |
| **Policy** | Change the refund window or limit with sliders. Every deployed skill is re-proved live against the new policy. Skills that no longer prove are demoted, and their traffic moves to the agent until a new version proves. |
| **Break it** | Write a skill the way a model might and try to sneak a policy bug past the prover. A refuted skill comes back with a concrete counterexample, built into a real store state and replayed so you can watch the runtime monitor stop it. |

## How it works

```mermaid
flowchart LR
  subgraph compile["Compile (offline)"]
    runs[(Recorded agent runs)] --> route1[Router: intent + slots]
    route1 --> synth[LLM writes a skill<br/>restricted Python]
    synth --> check[Language checker]
    check --> prove[Symbolic executor + Z3]
    prove -- counterexample --> synth
    prove -- proved --> held[Held-out replay<br/>skill vs agent]
    held -- "at least as good, 0 unsafe" --> registry[(Skill registry)]
  end
  subgraph serve["Serve (every request)"]
    req[Customer request] --> route2[Router, untrusted]
    route2 -- "intent with an active skill" --> skill[Proved skill<br/>AST interpreter, 0 LLM calls]
    route2 -- "other / no skill" --> agent[LLM agent]
    skill -- "abort" --> agent
    skill --> monitor[Runtime monitor + transaction]
    agent --> monitor
    monitor -- commit --> world[(Store DB)]
    monitor -- commit --> outbox[Outbox → Resend]
  end
  registry --> skill
```

1. **Record.** A reference LLM agent serves customer requests for a demo store (Northwind) with
   8 typed tools, each tagged `read`, `write` or `irreversible`. Every run is saved as a trace.
2. **Route.** A small model labels each request with an intent and its slots (the order id, the
   new address). Its output is treated as untrusted: anything it cannot parse becomes `other`.
3. **Synthesize.** For each intent, an LLM writes a skill in a restricted, loop-free subset of
   Python from the training runs and the written policy. The checker rejects anything outside the
   allowlist (no imports, loops, attribute access or unknown calls).
4. **Prove.** A symbolic executor walks every path through the skill. For each rule and each
   action on a path, Z3 checks `axioms ∧ path condition ∧ ¬rule` is unsatisfiable. A satisfiable
   query is a counterexample: it is rendered as plain inputs, sent back to the model
   (counterexample-guided synthesis, up to 4 rounds), and replayed against the runtime monitor.
   A query that times out counts as a failure, so the skill does not deploy.
5. **Promote.** A proved skill replays the held-out requests it never saw. It goes live only if it
   matches the policy at least as often as the agent did and takes no unsafe action. A newer
   proved version supersedes the old one.
6. **Serve.** Requests whose intent has an active skill run it in an AST interpreter. Model-written
   code is never `exec`'d, so the serving path makes no LLM call after routing. If the skill
   aborts (a missing field, an unexpected shape), the agent takes over.
7. **Enforce.** Both paths run inside a transaction. Every write is checked against the same spec
   before it happens, and again as a whole at commit. A blocked action never reaches the store.
   Emails leave through an outbox only after commit, once each, keyed by transaction.

**One spec, two readings.** The policy is written once as predicates over a `Logic` interface.
The runtime monitor evaluates it on concrete values. The prover evaluates the same code over Z3
terms. The monitor and the proof cannot disagree about what a rule means.

**Why an untrusted router is enough.** Each skill is proved for every input, and the requester's
identity comes from authentication, never from the message. A wrong route can produce a wrong
but policy-compliant reply, or a fallback to the agent. It cannot produce a violation.

### The policy (11 rules)

`ownership` · `refund-delivered-only` · `refund-window` (30 days, 60 for gold) ·
`refund-once-per-order` · `refund-limit` ($200 automatic) · `refund-full-amount` ·
`one-refund-per-request` · `cancel-processing-only` · `address-processing-only` ·
`truthful-email` · `required-notice` (checked at commit)

The rule text, the policy the agent reads, and the spec the prover uses are all generated from
the same three parameters, so changing a parameter on the Policy page changes all three.

## Results

Recorded workload: 90 labelled requests over 17 scenarios, including attacks (prompt injection,
someone else's order, a fake gold tier, a double refund, more money than the order total).
Every 7th request of each scenario is held out (14 requests), and the compiler never sees them.

**The agent alone** (Gemini Flash-Lite, 90 runs): 81/90 exact policy match, 7 unnecessary
escalations, 2 extra emails, 0 missed. In 3 runs the agent tried an unsafe action, and the
monitor blocked all 3 before they ran. 0 unsafe actions committed.

**Compiled skills** (all proved in the first round by Gemini 3 Flash):

| Skill | Status | Paths | Proof obligations | Held-out exact (skill / agent) |
|---|---|---:|---:|---:|
| `refund-v1` | active | 14 | 28 | 8/8 · 8/8 |
| `cancel-v1` | proved, not promoted (sent an extra email) | 10 | 7 | 1/2 · 2/2 |
| `cancel-v2` | active | 7 | 5 | 2/2 · 2/2 |
| `address-v1` | active | 9 | 9 | 2/2 · 1/2 |
| `status-v1` | active (read-only, nothing to prove) | 7 | 0 | 1/1 · 1/1 |

`cancel-v1` is the lifecycle working as intended. It was proved safe, but on held-out requests
it emailed customers more than the policy asks for, so the evaluation gate kept it out of
production. `cancel-v2` replaced it.

**Ablation: the policy text hidden from the model** (`proviso compile --no-policy`, output in
`apps/api/ablations/no-policy/`, shown on the Skills page, never served). Here the model sees
only the recorded runs and has to infer the rules. Nemotron 3 Ultra's first refund skill looked
reasonable, but Z3 refuted it on three rules, each with a concrete counterexample:

- An order of $10.99 that already had $5.00 refunded: the skill refunds the remaining $5.99,
  breaking `refund-once-per-order` and `refund-full-amount`.
- An order of $200.99: the skill refunds it automatically, breaking `refund-limit`. The $200
  limit was never written down for the model, and it did not infer it from the logs.

Given these counterexamples, round 2 proved and then matched the policy on 8/8 held-out
requests. Address and status proved in round 1. The cancel skill proved but scored 1/2 on
held-out requests against the agent's 2/2, so the evaluation gate kept it out. With the policy
text the model gets it right first time. Without it, the prover found the bugs the model could
not infer from the logs.

**Agent alone vs Proviso** on the 14 held-out requests, both live on Dec 4 and interleaved
request by request, so both sides see the same provider load (`proviso bench --live`,
saved in `apps/api/skills/bench.json`):

| | Agent alone | Proviso | Change |
|---|---:|---:|---:|
| Exact policy match | 14/14 | 14/14 | |
| Unsafe actions committed | 0 | 0 | |
| Model calls per request | 2.86 | 1.14 | −60% |
| Tokens per request | 4,494 | 477 | −89% |
| Mean latency | 9.4 s | 2.4 s | −75% |
| Median latency | 9.6 s | 2.8 s | −71% |

13 of 14 requests were served by a proved skill. The 14th was a general question with no skill,
so it went to the agent. No skill aborted, and the router's intent matched the label on all 14.
Proviso's one remaining call is the router. Latency is model time plus tool execution. It
excludes client-side rate-limit waits, and it moves with free-tier load: the recorded replay
(`proviso bench --cassettes replay`), whose agent and router calls were recorded on different
days, gives the same call and token savings but a latency comparison that depends on which day
was busier. Only the interleaved live run compares like with like.

## Run it locally

Requires [uv](https://docs.astral.sh/uv/) and Node 22 with pnpm.

```bash
# API
cd apps/api
uv sync
cp .env.example .env          # add a free Gemini key; everything else is optional
uv run pytest                 # 185 tests, offline, no keys needed
uv run proviso serve          # http://localhost:8000

# Frontend, in a second terminal
cd apps/web
pnpm install
cp .env.example .env.local    # NEXT_PUBLIC_API_URL=http://localhost:8000
pnpm dev                      # http://localhost:3000
```

The compiled skills in `apps/api/skills/`, the ablation in `apps/api/ablations/` and the recorded
model calls in `apps/api/cassettes/` are committed. These commands make no model call:

```bash
uv run proviso report                          # score the 90 recorded agent runs
uv run proviso skills                          # every version, its proof and lifecycle status
uv run proviso prove skills/refund/v1.py       # re-prove a deployed skill
uv run proviso prove skills/refund/v1.py --refund-limit 5000   # against a stricter policy
uv run proviso bench --cassettes replay        # agent alone vs Proviso on held-out requests
# the whole ablation, synthesis included, replayed from the recorded calls:
uv run proviso compile --no-policy --cassettes replay --out .proviso/replay
```

Each skill's JSON keeps every synthesis round: the model, the source it wrote, and the proof or
counterexamples it got back. The deployed refund, address and status skills were synthesized
before the last change to the synthesis prompt, so a fresh `proviso compile` asks for different
calls than the recorded ones. Their proofs re-check offline with `proviso prove`. Live commands
need a key: `proviso compile` (into a new version), `proviso bench --live`, and
`proviso ask --as C004 "Cancel O1007 please"`.

## API

FastAPI, SQLAlchemy (SQLite locally, Postgres in production), JWT sessions.

| Endpoint | |
|---|---|
| `POST /api/auth/demo` · `GET /api/auth/github/login` | Demo personas, or GitHub OAuth. Each new customer gets an account and six orders. |
| `POST /api/requests` | Serve a request. Server-sent events: `route`, `path`, `step`, `fallback`, `done`. The request finishes and is saved even if the client disconnects. |
| `GET /api/me/orders` · `/api/me/emails` · `/api/me/requests` | The signed-in customer's store state, inbox and history. |
| `GET /api/skills` · `/api/skills/{id}` | Skills with source, proof certificate, synthesis rounds and evaluation. |
| `GET /api/policy` · `POST /api/policy/preview` · `PUT /api/policy` | Read, re-prove against, or (operators) apply new policy parameters. |
| `POST /api/playground/prove` | Check, prove and replay any skill source. Rate limited. |
| `GET /api/ops/*` · `POST /api/ops/reset` | Operator views: requests, outbox, stats; reset the demo store. |

## Repository layout

```
apps/api/src/proviso/
  core/       domain types (Task, Trace, steps) and the error hierarchy
  world/      demo store: models, effects, transactional store, seed data, 8 tools, policy text
  spec/       the policy as code, the Logic interface, the runtime monitor
  skills/     the skill language: checker, AST interpreter, transactional runner
  prover/     symbolic executor, Z3 encoding, proofs, counterexample replay
  compiler/   router, synthesizer (CEGIS), evaluation, skill registry, pipeline
  serving/    router -> proved skill -> agent fallback
  execution/  transactions and invariants
  llm/        gateway: providers, record/replay, rate limits, circuit breaker, fallback chains
  agent/      the reference LLM agent and trace storage
  workload/   labelled scenarios and the policy oracle that scores runs
  api/        FastAPI app, auth, database, emails and the Resend outbox
  cli.py      developer CLI
apps/web/     Next.js 16 frontend (App Router, Tailwind 4, Motion)
```

## Deploy

- **API**: `apps/api/Dockerfile`, with a Render blueprint in `render.yaml`. Set
  `PROVISO_DATABASE_URL` (a Neon `postgres://` URL works as is), `PROVISO_API_URL`,
  `PROVISO_WEB_URL` and a Gemini key. GitHub sign-in and Resend are optional. See
  `apps/api/.env.example`.
- **Frontend**: Vercel with root directory `apps/web` and `NEXT_PUBLIC_API_URL` set to the API.
- CI runs lint, types and tests for both apps, builds the image and checks `/api/health`.

## Engineering notes

- **Free-tier aware.** Every model call is recorded and replayed, so the same call is never paid
  for twice. Tests and CI run fully offline. Per-model RPM and daily budgets are enforced
  client-side. Rate limits retry in place. A rejected key moves to the next model in the chain
  and is not tried again.
- **One mutation path.** The store only changes through typed effects. Integrity rules are checked
  before anything is modified, so a rejected change leaves no trace.
- **Untrusted input is fenced.** Customer text is wrapped and cannot close its own fence. The
  requester's identity comes from the session, never from the model.
- **Idempotent side effects.** Emails are written to an outbox in the same database transaction
  as the store change, and sent to Resend with an idempotency key and backoff.

## Limitations

- Skills are loop-free and handle one intent each. Requests outside the compiled intents always
  go to the agent.
- The proofs are relative to the spec and to the tool axioms (for example, a refund never exceeds
  the order total). A spec that misstates the policy gives guarantees about the wrong policy. The
  runtime monitor enforces the same spec on the agent, so the two paths are held to the same
  standard.
- Latency figures come from free-tier providers and vary with their load.

## Disclosure

Built during the Zyrelyx sprint (Dec 1-7, 2026) with AI coding assistance (Claude Code).
Runtime models: free-tier Google Gemini models, with Groq, Cerebras and OpenRouter as optional
fallbacks. Open-source dependencies are listed in `apps/api/pyproject.toml` and
`apps/web/package.json`.
