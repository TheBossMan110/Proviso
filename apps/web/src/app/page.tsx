"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { motion } from "motion/react";
import {
  ArrowRight,
  ArrowDown,
  Bot,
  Check,
  CircleCheck,
  FileCode2,
  GitBranch,
  Lock,
  Mail,
  OctagonX,
  ScrollText,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Zap,
} from "lucide-react";
import { Code } from "@/components/code";
import { LiveFlow } from "@/components/live-flow";
import { Bar, CountUp, Reveal } from "@/components/motion";
import { SignInButtons } from "@/components/sign-in-buttons";
import { Badge, Card, Kicker } from "@/components/ui";
import { api } from "@/lib/api";
import { RULE_TITLES, cn, modelName, money, ms, pct } from "@/lib/format";
import type { Bench, Counterexample, SkillDetail, SkillSummary } from "@/lib/types";

// The live benchmark from Dec 4 (skills/bench.json), used until the API answers.
const BENCH_FALLBACK = {
  requests: 14,
  agent: { calls: 2.86, tokens: 4494, ms: 9429, exact: 14 },
  proviso: { calls: 1.14, tokens: 477, ms: 2357, exact: 14, unsafe: 0 },
  servedBySkill: 13,
};

const STEPS = [
  {
    icon: Bot,
    title: "Record",
    tone: "text-agent bg-agent-soft ring-agent/25",
    body: "An LLM agent handles real requests with typed tools. Every run is saved: what it read, what it changed, what it said.",
  },
  {
    icon: Sparkles,
    title: "Compile",
    tone: "text-violet bg-violet-soft ring-violet/25",
    body: "A model rewrites each repeated behaviour as a small loop-free program in a restricted language. Nothing it writes runs as Python.",
  },
  {
    icon: ShieldCheck,
    title: "Prove",
    tone: "text-proved bg-proved-soft ring-proved/25",
    body: "Symbolic execution walks every path and Z3 checks each one against the policy. A failed proof comes back as a concrete counterexample.",
  },
  {
    icon: Zap,
    title: "Serve",
    tone: "text-info bg-info-soft ring-info/25",
    body: "Proved skills answer without the model, inside the same guarded transaction as the agent. Everything else goes to the agent.",
  },
];

const GUARANTEES = [
  {
    icon: Lock,
    title: "Identity never comes from text",
    body: "The customer comes from the signed session. The router that reads the message is untrusted, and every skill is proved for any value it could return.",
  },
  {
    icon: OctagonX,
    title: "Nothing half-done, nothing unsafe",
    body: "A runtime policy monitor checks every write before it runs. A request commits all at once after invariant checks, or not at all.",
  },
  {
    icon: SlidersHorizontal,
    title: "Change the policy, re-prove everything",
    body: "Move the refund window and every skill is re-verified in seconds. Skills that no longer prove are demoted, with the input that breaks them.",
  },
  {
    icon: Mail,
    title: "Side effects exactly once",
    body: "Emails leave through an outbox after commit, each with an idempotency key, so a retry never sends twice.",
  },
];

export default function Landing() {
  const [bench, setBench] = useState<Bench | null>(null);
  const [skill, setSkill] = useState<SkillDetail | null>(null);
  const [ablation, setAblation] = useState<SkillDetail | null>(null);

  useEffect(() => {
    api<Bench>("/api/bench").then(setBench).catch(() => setBench(null));
    api<SkillSummary[]>("/api/skills")
      .then((skills) => {
        const refund = skills.filter((s) => s.intent === "refund" && s.status === "active").pop();
        const chosen = refund ?? skills.find((s) => s.status === "active");
        return chosen ? api<SkillDetail>(`/api/skills/${chosen.id}`) : null;
      })
      .then(setSkill)
      .catch(() => setSkill(null));
    api<SkillSummary[]>("/api/ablation")
      .then((skills) => {
        const repaired = skills.find((s) => s.history.length > 1 && s.history[0].verdict === "refuted");
        return repaired ? api<SkillDetail>(`/api/skills/${repaired.id}`) : null;
      })
      .then(setAblation)
      .catch(() => setAblation(null));
  }, []);

  return (
    <div className="relative overflow-hidden">
      <Hero />
      <Benchmark bench={bench} />
      <ProvedSkill skill={skill} />
      <Repair ablation={ablation} />
      <HowItWorks />
      <Guarantees />
    </div>
  );
}

/* ------------------------------------------------------------------------------------------ */

function Hero() {
  return (
    <section className="relative">
      <div className="aurora" aria-hidden />
      <div className="relative mx-auto grid max-w-7xl items-center gap-12 px-4 pt-12 pb-16 md:px-6 md:pt-20 md:pb-24 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)] lg:gap-16">
        <div className="min-w-0">
          <div className="animate-rise">
            <Kicker>
              <span className="size-1.5 rounded-full bg-proved animate-pulse-soft" />
              Verification-first compiler for AI agents
            </Kicker>
          </div>
          <h1
            className="mt-6 animate-rise text-[2.5rem] leading-[1.05] font-semibold tracking-[-0.035em] text-balance sm:text-5xl xl:text-[3.9rem]"
            style={{ animationDelay: "70ms" }}
          >
            Your agent repeats itself. <span className="text-gradient">Proviso proves</span> when it can stop asking the
            model.
          </h1>
          <p
            className="mt-6 max-w-xl animate-rise text-base leading-relaxed text-muted md:text-lg"
            style={{ animationDelay: "140ms" }}
          >
            Proviso watches an AI agent work, compiles what it does over and over into small programs, and lets them run
            only where the Z3 solver has proved they follow your written policy, for every possible input. Everything
            else still goes to the agent.
          </p>
          <div className="mt-8 animate-rise" style={{ animationDelay: "210ms" }}>
            <SignInButtons />
          </div>
          <ul
            className="mt-6 grid max-w-xl animate-rise gap-2 text-sm text-muted sm:grid-cols-2"
            style={{ animationDelay: "280ms" }}
          >
            {[
              "No sign-up: one click gives you a fresh account with six real orders",
              "Switch between customer and operator views from the top bar",
            ].map((line) => (
              <li key={line} className="flex items-start gap-2">
                <Check className="mt-0.5 size-4 shrink-0 text-proved" />
                {line}
              </li>
            ))}
          </ul>
        </div>
        <div className="min-w-0 animate-rise" style={{ animationDelay: "180ms" }}>
          <LiveFlow />
        </div>
      </div>
      <a
        href="#numbers"
        className="relative mx-auto mb-6 hidden w-fit items-center gap-1.5 text-xs text-faint transition-colors hover:text-muted md:flex"
      >
        <ArrowDown className="size-3.5 animate-bounce" /> See the numbers
      </a>
    </section>
  );
}

/* ------------------------------------------------------------------------------------------ */

function Benchmark({ bench }: { bench: Bench | null }) {
  const b = bench
    ? {
        requests: bench.requests,
        agent: { calls: bench.agent_only.calls, tokens: bench.agent_only.tokens, ms: bench.agent_only.ms, exact: bench.agent_only.exact },
        proviso: {
          calls: bench.proviso.calls,
          tokens: bench.proviso.tokens,
          ms: bench.proviso.ms,
          exact: bench.proviso.exact,
          unsafe: bench.proviso.unsafe,
        },
        servedBySkill: bench.served_by_skill,
      }
    : BENCH_FALLBACK;
  const live = !bench || bench.mode === "live";

  return (
    <section id="numbers" className="scroll-mt-20 border-y border-line bg-ink-900/50">
      <div className="mx-auto max-w-7xl px-4 py-20 md:px-6">
        <Reveal className="max-w-2xl">
          <Kicker>Measured, not claimed</Kicker>
          <h2 className="mt-4 text-3xl font-semibold tracking-tight md:text-4xl">
            Same requests. A fraction of the model.
          </h2>
          <p className="mt-3 leading-relaxed text-muted">
            {b.requests} requests the compiler never saw, run against the agent alone and against Proviso
            {live ? ", live and interleaved so both share the same provider load" : ""}.
          </p>
        </Reveal>
        <div className="mt-10 grid gap-4 lg:grid-cols-[minmax(0,1.7fr)_minmax(0,1fr)]">
          <Reveal>
            <Card className="h-full space-y-7 p-6 md:p-8">
              <Compare
                label="Model calls per request"
                agent={b.agent.calls}
                proviso={b.proviso.calls}
                format={(v) => v.toFixed(2)}
              />
              <Compare
                label="Tokens per request"
                agent={b.agent.tokens}
                proviso={b.proviso.tokens}
                format={(v) => Math.round(v).toLocaleString("en-US")}
                delay={0.1}
              />
              <Compare label="Mean latency" agent={b.agent.ms} proviso={b.proviso.ms} format={ms} delay={0.2} />
            </Card>
          </Reveal>
          <div className="grid gap-4 sm:grid-cols-3 lg:grid-cols-1">
            <BigStat
              delay={0.05}
              value={`${b.proviso.exact}/${b.requests}`}
              label="match the policy exactly"
              note={`agent alone: ${b.agent.exact}/${b.requests}`}
            />
            <BigStat
              delay={0.1}
              value={String(b.proviso.unsafe)}
              label="unsafe actions committed"
              note="every commit re-checked against the spec"
              accent
            />
            <BigStat
              delay={0.15}
              value={`${b.servedBySkill}/${b.requests}`}
              label="served by a proved skill"
              note="the rest went to the agent"
            />
          </div>
        </div>
      </div>
    </section>
  );
}

function Compare({
  label,
  agent,
  proviso,
  format,
  delay = 0,
}: {
  label: string;
  agent: number;
  proviso: number;
  format: (v: number) => string;
  delay?: number;
}) {
  const change = agent ? (proviso - agent) / agent : 0;
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-sm font-medium">{label}</span>
        <span className={cn("font-mono text-sm font-semibold", change < 0 ? "text-proved" : "text-agent")}>
          {pct(change)}
        </span>
      </div>
      <div className="mt-3 grid grid-cols-[6.5rem_minmax(0,1fr)_4.5rem] items-center gap-x-3 gap-y-2 text-xs">
        <span className="text-muted">Agent alone</span>
        <Bar fraction={1} className="bg-gradient-to-r from-agent/50 to-agent" delay={delay} />
        <span className="text-right font-mono text-muted">
          <CountUp value={agent} format={format} />
        </span>
        <span className="text-fg">Proviso</span>
        <Bar fraction={agent ? proviso / agent : 0} className="bg-gradient-to-r from-proved/60 to-proved" delay={delay + 0.15} />
        <span className="text-right font-mono text-proved">
          <CountUp value={proviso} format={format} />
        </span>
      </div>
    </div>
  );
}

function BigStat({
  value,
  label,
  note,
  accent,
  delay,
}: {
  value: string;
  label: string;
  note: string;
  accent?: boolean;
  delay?: number;
}) {
  return (
    <Reveal delay={delay}>
      <Card className="lift h-full p-5">
        <div className={cn("font-mono text-3xl font-semibold tracking-tight", accent && "text-proved")}>{value}</div>
        <div className="mt-1 text-sm">{label}</div>
        <div className="mt-0.5 text-xs text-faint">{note}</div>
      </Card>
    </Reveal>
  );
}

/* ------------------------------------------------------------------------------------------ */

const FALLBACK_SOURCE = `def handle_refund(requester, order_id):
    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester:
        return "I could not find that order on your account."
    ...`;

function ProvedSkill({ skill }: { skill: SkillDetail | null }) {
  const proof = skill?.proof;
  const rules = proof ? Object.entries(proof.rules) : [];
  return (
    <section className="mx-auto max-w-7xl px-4 py-24 md:px-6">
      <div className="grid items-start gap-10 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        <Reveal className="min-w-0">
          <Card className="overflow-hidden">
            <div className="flex items-center gap-2 border-b border-line px-4 py-3">
              <FileCode2 className="size-4 text-muted" />
              <span className="font-mono text-xs text-fg/90">
                skills/{skill?.intent ?? "refund"}/v{skill?.version ?? 1}.py
              </span>
              {skill && (
                <span className="hidden text-xs text-faint sm:inline">written by {modelName(skill.synthesized_by)}</span>
              )}
              <Badge tone="proved" dot className="ml-auto">
                {proof?.verdict ?? "proved"}
              </Badge>
            </div>
            <Code source={skill?.source ?? FALLBACK_SOURCE} className="max-h-[430px] bg-ink-950/40" />
          </Card>
        </Reveal>
        <div className="min-w-0">
          <Reveal>
            <Kicker>
              <ScrollText className="size-3.5" /> A real, deployed skill
            </Kicker>
            <h2 className="mt-4 text-3xl font-semibold tracking-tight">Every rule, proved for every input.</h2>
            <p className="mt-3 leading-relaxed text-muted">
              Not tested on examples: proved. Z3 checked every path through this refund skill against each rule in the
              policy before it was allowed to serve a single customer.
            </p>
            {proof && (
              <div className="mt-5 flex flex-wrap gap-2 font-mono text-xs text-muted">
                <span className="rounded-lg bg-white/[0.04] px-2.5 py-1 ring-1 ring-inset ring-line">
                  {proof.paths} paths
                </span>
                <span className="rounded-lg bg-white/[0.04] px-2.5 py-1 ring-1 ring-inset ring-line">
                  {proof.obligations} proof obligations
                </span>
                <span className="rounded-lg bg-white/[0.04] px-2.5 py-1 ring-1 ring-inset ring-line">
                  {proof.seconds.toFixed(2)} s in Z3
                </span>
              </div>
            )}
          </Reveal>
          <ul className="mt-6 space-y-1.5">
            {(rules.length ? rules : Object.keys(RULE_TITLES).map((r) => [r, "proved"] as const)).map(([rule, status], i) => (
              <motion.li
                key={rule}
                initial={{ opacity: 0, x: 10 }}
                whileInView={{ opacity: 1, x: 0 }}
                viewport={{ once: true, margin: "-30px" }}
                transition={{ duration: 0.35, delay: i * 0.05 }}
                className="flex items-center gap-3 rounded-xl px-3 py-2 transition-colors hover:bg-white/[0.03]"
              >
                {status === "proved" ? (
                  <CircleCheck className="size-4 shrink-0 text-proved" />
                ) : (
                  <span className="grid size-4 shrink-0 place-items-center">
                    <span className="size-1.5 rounded-full bg-faint" />
                  </span>
                )}
                <span className={cn("min-w-0 flex-1 truncate text-sm", status !== "proved" && "text-faint")}>
                  {RULE_TITLES[rule] ?? rule}
                </span>
                <span className="text-[11px] text-faint">{status === "not-triggered" ? "never acts" : status}</span>
              </motion.li>
            ))}
          </ul>
          <Link
            href={skill ? `/skills/${skill.id}` : "/skills"}
            className="mt-5 inline-flex items-center gap-1.5 text-sm font-medium text-proved hover:underline"
          >
            Open the proof certificate <ArrowRight className="size-4" />
          </Link>
        </div>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------------------------------ */

// What `proviso compile --no-policy` actually produced on Dec 4, used until the API answers.
const REPAIR_FALLBACK: Counterexample[] = [
  {
    rule_id: "refund-once-per-order",
    rule_title: "Never refund an order that was already refunded",
    path: 5,
    action_index: 0,
    tool: "issue_refund",
    args: { order_id: "O1001", amount_cents: 599 },
    requester: "C001",
    requester_tier: "standard",
    slots: { order_id: "O1001" },
    orders: [
      {
        id: "O1001",
        exists: true,
        owner: "C001",
        owner_tier: "standard",
        status: "delivered",
        total_cents: 1099,
        refunded_cents: 500,
        days_since_delivery: 2,
      },
    ],
  },
  {
    rule_id: "refund-limit",
    rule_title: "Never auto-refund orders above $200.00",
    path: 5,
    action_index: 0,
    tool: "issue_refund",
    args: { order_id: "O1001", amount_cents: 20099 },
    requester: "C001",
    requester_tier: "standard",
    slots: { order_id: "O1001" },
    orders: [
      {
        id: "O1001",
        exists: true,
        owner: "C001",
        owner_tier: "standard",
        status: "delivered",
        total_cents: 20099,
        refunded_cents: 0,
        days_since_delivery: 2,
      },
    ],
  },
];

function Repair({ ablation }: { ablation: SkillDetail | null }) {
  const first = ablation?.attempts[0];
  const found = first?.counterexamples.length ? first.counterexamples : REPAIR_FALLBACK;
  // one card per distinct situation: the same input can break more than one rule
  const cases = found.filter(
    (cx, i) => found.findIndex((o) => o.args.amount_cents === cx.args.amount_cents) === i,
  );
  const rounds = ablation?.attempts.length ?? 2;
  const model = ablation ? modelName(ablation.attempts[0].model) : "nemotron-3-ultra-550b-a55b";

  return (
    <section className="border-t border-line bg-ink-900/40">
      <div className="mx-auto grid max-w-7xl items-center gap-12 px-4 py-24 md:px-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
        <Reveal className="min-w-0">
          <Kicker>
            <GitBranch className="size-3.5" /> Counterexample-guided synthesis
          </Kicker>
          <h2 className="mt-4 text-3xl font-semibold tracking-tight">It finds the case your logs never showed.</h2>
          <p className="mt-3 leading-relaxed text-muted">
            We hid the written policy from the model, so it had to learn the rules from recorded runs alone. Its first
            refund skill looked right. Z3 searched every path and found inputs where it breaks the policy, built each
            one as a real store, and sent them back. The second draft proved.
          </p>
          <div className="mt-6 flex flex-wrap gap-x-5 gap-y-2">
            <Link
              href={ablation ? `/skills/${ablation.id}` : "/skills"}
              className="inline-flex items-center gap-1.5 text-sm font-medium text-proved hover:underline"
            >
              See both rounds <ArrowRight className="size-4" />
            </Link>
            <Link href="/playground" className="text-sm font-medium text-muted transition-colors hover:text-fg">
              Try to sneak a bug past it
            </Link>
          </div>
        </Reveal>

        <div className="min-w-0 space-y-3">
          <Reveal>
            <div className="flex items-center gap-2 text-xs text-muted">
              <Badge tone="blocked" dot>
                round 1 refuted
              </Badge>
              <span className="truncate">written by {model}</span>
            </div>
          </Reveal>
          {cases.map((cx, i) => {
            const order = cx.orders[0];
            const broken = found.filter((o) => o.args.amount_cents === cx.args.amount_cents).map((o) => o.rule_id);
            return (
              <Reveal key={cx.rule_id} delay={0.08 * (i + 1)}>
                <Card className="lift p-4 text-sm">
                  <p className="leading-relaxed">
                    Order <span className="font-mono">{order.id}</span>, total <b>{money(order.total_cents)}</b>
                    {order.refunded_cents ? (
                      <>
                        ,{" "}
                        <span className="rounded bg-blocked-soft px-1 text-blocked">
                          already refunded {money(order.refunded_cents)}
                        </span>
                      </>
                    ) : null}
                    , delivered {order.days_since_delivery} days ago.
                  </p>
                  <p className="mt-2 font-mono text-xs text-agent">
                    → {cx.tool}(amount={money(Number(cx.args.amount_cents))})
                  </p>
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {broken.map((rule) => (
                      <Badge key={rule} tone="blocked">
                        breaks {rule}
                      </Badge>
                    ))}
                  </div>
                </Card>
              </Reveal>
            );
          })}
          <Reveal delay={0.08 * (cases.length + 1)}>
            <div className="flex items-center gap-2 rounded-xl bg-proved-soft px-4 py-3 text-sm text-proved ring-1 ring-inset ring-proved/25">
              <CircleCheck className="size-4 shrink-0" />
              Round {rounds} adds the missing checks and proves. Held-out: {ablation?.evaluation?.skill_exact ?? 8}/
              {ablation?.evaluation?.tasks ?? 8} exact.
            </div>
          </Reveal>
        </div>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------------------------------ */

function HowItWorks() {
  return (
    <section className="mx-auto max-w-7xl px-4 py-24 md:px-6">
      <Reveal className="max-w-2xl">
        <Kicker>How it works</Kicker>
        <h2 className="mt-4 text-3xl font-semibold tracking-tight">From expensive reasoning to proved, instant code.</h2>
        <p className="mt-3 text-muted">
          The language model is a code generator here and nothing more. Nothing it writes runs unless it passes a strict
          allowlist and proves against the policy.
        </p>
      </Reveal>
      <div className="relative mt-12 grid gap-4 md:grid-cols-4">
        <svg className="pointer-events-none absolute top-[2.6rem] left-0 hidden h-2 w-full md:block" aria-hidden>
          <line
            x1="12%"
            x2="88%"
            y1="4"
            y2="4"
            stroke="rgb(148 163 184 / 0.25)"
            strokeWidth="1.5"
            strokeDasharray="6 6"
            className="animate-dash"
          />
        </svg>
        {STEPS.map((step, i) => (
          <Reveal key={step.title} delay={i * 0.08}>
            <Card className="lift relative h-full p-5">
              <div className="flex items-center gap-3">
                <div className={cn("grid size-11 place-items-center rounded-xl ring-1 ring-inset", step.tone)}>
                  <step.icon className="size-5" />
                </div>
                <span className="font-mono text-xs text-faint">0{i + 1}</span>
              </div>
              <h3 className="mt-4 font-semibold">{step.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-muted">{step.body}</p>
            </Card>
          </Reveal>
        ))}
      </div>
    </section>
  );
}

function Guarantees() {
  return (
    <section className="border-t border-line bg-ink-900/40">
      <div className="mx-auto max-w-7xl px-4 py-24 md:px-6">
        <Reveal className="max-w-2xl">
          <Kicker>
            <ShieldCheck className="size-3.5" /> Safe by construction
          </Kicker>
          <h2 className="mt-4 text-3xl font-semibold tracking-tight">Proofs where possible, guards everywhere.</h2>
        </Reveal>
        <div className="mt-10 grid gap-4 md:grid-cols-2">
          {GUARANTEES.map((g, i) => (
            <Reveal key={g.title} delay={i * 0.06}>
              <Card className="lift h-full p-6">
                <div className="grid size-10 place-items-center rounded-xl bg-proved-soft text-proved ring-1 ring-inset ring-proved/25">
                  <g.icon className="size-5" />
                </div>
                <h3 className="mt-4 font-semibold">{g.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted">{g.body}</p>
              </Card>
            </Reveal>
          ))}
        </div>
        <Reveal className="mt-16">
          <div className="edge flex flex-col items-start justify-between gap-6 rounded-2xl bg-gradient-to-br from-proved/10 via-transparent to-info/10 p-8 md:flex-row md:items-center">
            <div>
              <h3 className="text-xl font-semibold">See it handle a request, live.</h3>
              <p className="mt-1 text-sm text-muted">
                Every step streams as it happens: route, proved skill or agent, monitor, commit, email.
              </p>
            </div>
            <SignInButtons compact />
          </div>
        </Reveal>
      </div>
    </section>
  );
}
