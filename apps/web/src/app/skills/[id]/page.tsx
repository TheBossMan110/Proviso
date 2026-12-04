"use client";

import Link from "next/link";
import { Suspense, use, useEffect, useState } from "react";
import { ArrowLeft, EyeOff, FileCode2, FlaskConical, History, ScrollText, TriangleAlert } from "lucide-react";
import { Code } from "@/components/code";
import { CounterexampleCard, ProofStats, RuleTable } from "@/components/proof";
import { Badge, Card, CardHeader, Empty, Skeleton, statusTone } from "@/components/ui";
import { api } from "@/lib/api";
import { cn, modelName } from "@/lib/format";
import type { SkillDetail } from "@/lib/types";

export default function SkillPage({ params }: PageProps<"/skills/[id]">) {
  return (
    <Suspense fallback={<Loading />}>
      <SkillView params={params} />
    </Suspense>
  );
}

function Loading() {
  return (
    <div className="mx-auto grid max-w-7xl gap-5 px-4 py-10 md:px-6 lg:grid-cols-2">
      <Skeleton className="h-96" />
      <Skeleton className="h-96" />
    </div>
  );
}

function SkillView({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [skill, setSkill] = useState<SkillDetail | null>(null);
  const [missing, setMissing] = useState(false);
  const [round, setRound] = useState<number | null>(null);

  useEffect(() => {
    api<SkillDetail>(`/api/skills/${id}`)
      .then((detail) => {
        setSkill(detail);
        // the ablation's point is its first, refuted draft: open on that round
        if (detail.ablation && detail.attempts[0]?.verdict === "refuted") setRound(1);
      })
      .catch(() => setMissing(true));
  }, [id]);

  if (missing) {
    return (
      <div className="mx-auto max-w-7xl px-4 py-20">
        <Empty title="No such skill">
          <Link href="/skills" className="text-proved">
            Back to skills
          </Link>
        </Empty>
      </div>
    );
  }
  if (!skill) return <Loading />;

  const attempt = round !== null ? skill.attempts.find((a) => a.round === round) : null;
  const source = attempt?.source ?? skill.source;
  const ev = skill.evaluation;

  return (
    <div className="mx-auto max-w-7xl px-4 py-8 md:px-6">
      <Link href="/skills" className="inline-flex items-center gap-1.5 text-sm text-muted hover:text-fg">
        <ArrowLeft className="size-4" /> Skills
      </Link>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <h1 className="font-mono text-2xl font-semibold tracking-tight">{skill.id}</h1>
        {skill.ablation ? (
          <Badge tone="agent">ablation · not served</Badge>
        ) : (
          <Badge tone={statusTone(skill.status)} dot>
            {skill.status}
          </Badge>
        )}
        <span className="text-sm text-muted">
          written by <span className="font-mono text-fg/80">{modelName(skill.synthesized_by)}</span> in{" "}
          {skill.rounds} round{skill.rounds === 1 ? "" : "s"}
        </span>
      </div>
      {skill.ablation && (
        <div className="mt-4 flex items-start gap-2 rounded-xl border border-agent/30 bg-agent-soft px-4 py-3 text-sm text-agent">
          <EyeOff className="mt-0.5 size-4 shrink-0" />
          Compiled with the written policy hidden from the model, which had only the recorded runs.
          Open the rounds below to see the counterexamples Z3 sent back. Shown for comparison. This
          skill never serves requests.
        </div>
      )}
      {skill.demoted_by_policy && (
        <div className="mt-4 flex items-start gap-2 rounded-xl border border-blocked/30 bg-blocked-soft px-4 py-3 text-sm text-blocked">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" />
          The current policy changed and this skill no longer proves. It is demoted: its requests
          go to the AI agent until a new version proves.
        </div>
      )}
      {skill.notes.map((note) => (
        <p key={note} className="mt-2 text-sm text-muted">
          {note}
        </p>
      ))}

      <div className="mt-6 grid gap-5 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <div className="min-w-0 space-y-5">
          <Card className="overflow-hidden">
            <CardHeader
              icon={<FileCode2 className="size-4" />}
              title={
                attempt
                  ? `Round ${attempt.round} draft`
                  : `${skill.ablation ? "ablations/no-policy" : "skills"}/${skill.intent}/v${skill.version}.py`
              }
              subtitle="Restricted, loop-free Python. Interpreted by Proviso, never executed by Python."
            />
            <Code source={source} className="max-h-[560px] border-t border-line bg-ink-950/40" />
          </Card>

          {skill.attempts.length > 0 && (
            <Card>
              <CardHeader
                icon={<History className="size-4" />}
                title="Counterexample-guided synthesis"
                subtitle="Each round: the model writes, the checker validates, Z3 proves or answers with a counterexample."
              />
              <ol className="space-y-2 px-5 pb-5">
                {skill.attempts.map((a) => (
                  <li key={a.round}>
                    <button
                      onClick={() => setRound(round === a.round ? null : a.round)}
                      className={cn(
                        "flex w-full items-center gap-3 rounded-xl border px-3 py-2.5 text-left text-sm transition",
                        round === a.round ? "border-line-strong bg-white/[0.05]" : "border-line hover:border-line-strong",
                      )}
                    >
                      <span className="grid size-6 place-items-center rounded-md bg-ink-800 font-mono text-xs">{a.round}</span>
                      <Badge tone={a.verdict === "proved" ? "proved" : a.verdict === "invalid" ? "agent" : "blocked"}>
                        {a.verdict}
                      </Badge>
                      <span className="min-w-0 flex-1 truncate text-xs text-muted">
                        {a.problems[0] ??
                          (a.counterexamples.length
                            ? `counterexample: ${a.counterexamples.map((c) => c.rule_id).join(", ")}`
                            : "proved for every input")}
                      </span>
                      <span className="font-mono text-[11px] text-faint">{modelName(a.model)}</span>
                    </button>
                    {round === a.round && a.counterexamples.length > 0 && (
                      <div className="mt-2 space-y-2">
                        {a.counterexamples.map((cx) => (
                          <CounterexampleCard key={cx.rule_id} cx={cx} />
                        ))}
                      </div>
                    )}
                  </li>
                ))}
              </ol>
            </Card>
          )}
        </div>

        <div className="min-w-0 space-y-5">
          {skill.proof && (
            <Card className="overflow-hidden">
              <CardHeader
                icon={<ScrollText className="size-4" />}
                title="Proof certificate"
                subtitle={`${skill.proof.spec} · ${skill.proof.solver}`}
              />
              <div className="px-5 pb-4">
                <ProofStats proof={skill.proof} />
              </div>
              <div className="border-t border-line">
                <RuleTable proof={skill.proof} previous={skill.demoted_by_policy ? skill.shipped_proof : null} />
              </div>
              {skill.proof.counterexamples.length > 0 && (
                <div className="space-y-2 border-t border-line p-4">
                  {skill.proof.counterexamples.map((cx) => (
                    <CounterexampleCard key={cx.rule_id} cx={cx} />
                  ))}
                </div>
              )}
              {skill.proof.abort_reasons.length > 0 && (
                <div className="border-t border-line px-5 py-3 text-xs text-muted">
                  {skill.proof.abort_reasons.length} path(s) stop safely without acting (for example on a
                  missing field), and those requests go to the agent.
                </div>
              )}
            </Card>
          )}

          {ev && (
            <Card>
              <CardHeader
                icon={<FlaskConical className="size-4" />}
                title="Held-out evaluation"
                subtitle="Requests never shown to the model, replayed through the skill and scored against the policy."
              />
              <div className="grid grid-cols-3 gap-3 px-5 pb-5 text-center">
                <Stat label="skill exact" value={`${ev.skill_exact}/${ev.tasks}`} good={ev.skill_exact >= ev.agent_exact} />
                <Stat label="agent exact" value={`${ev.agent_exact}/${ev.tasks}`} />
                <Stat label="unsafe" value={String(ev.unsafe)} good={ev.unsafe === 0} />
              </div>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}

function Stat({ label, value, good }: { label: string; value: string; good?: boolean }) {
  return (
    <div className="rounded-xl bg-ink-900/70 px-2 py-3 ring-1 ring-inset ring-line">
      <div className={cn("font-mono text-xl font-semibold", good && "text-proved")}>{value}</div>
      <div className="text-[10px] uppercase tracking-wider text-faint">{label}</div>
    </div>
  );
}
