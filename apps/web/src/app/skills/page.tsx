"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { motion } from "motion/react";
import { ArrowRight, ArrowUpRight, FileCode2, FlaskConical, ShieldCheck } from "lucide-react";
import { Badge, Card, Kicker, PageHeader, Skeleton, statusTone } from "@/components/ui";
import { api } from "@/lib/api";
import { modelName } from "@/lib/format";
import type { Health, SkillSummary } from "@/lib/types";

const INTENT_COPY: Record<string, string> = {
  refund: "Refund damaged, defective or wrong items",
  cancel: "Cancel orders that have not shipped",
  address: "Change the shipping address before shipping",
  status: "Answer where an order is",
};

export default function SkillsPage() {
  const [skills, setSkills] = useState<SkillSummary[] | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [ablation, setAblation] = useState<SkillSummary[]>([]);

  useEffect(() => {
    api<SkillSummary[]>("/api/skills").then(setSkills).catch(() => setSkills([]));
    api<SkillSummary[]>("/api/ablation").then(setAblation).catch(() => setAblation([]));
    api<Health>("/api/health").then(setHealth).catch(() => setHealth(null));
  }, []);

  const intents = skills ? [...new Set(skills.map((s) => s.intent))] : [];

  return (
    <div className="mx-auto max-w-7xl px-4 py-10 md:px-6">
      <PageHeader
        kicker={
          <Kicker>
            <ShieldCheck className="size-3.5 text-proved" /> Compiled skills
            {health && <span className="font-mono text-faint">policy {health.policy}</span>}
          </Kicker>
        }
        title="Every skill, every proof, every version."
      >
        Each skill was written by a model from recorded agent runs, checked against the language
        allowlist, proved against the policy with Z3, and replayed on held-out requests. Only
        skills at least as good as the agent go active.
      </PageHeader>

      {!skills && (
        <div className="grid gap-4 md:grid-cols-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-44" />
          ))}
        </div>
      )}

      <div className="grid gap-4 md:grid-cols-2">
        {intents.map((intent, i) => {
          const versions = skills!.filter((s) => s.intent === intent).sort((a, b) => b.version - a.version);
          const current = versions.find((s) => s.status === "active") ?? versions[0];
          return (
            <motion.div
              key={intent}
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: i * 0.06 }}
            >
              <Card className="h-full p-5">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <FileCode2 className="size-4 text-muted" />
                      <h2 className="font-semibold capitalize">{intent}</h2>
                    </div>
                    <p className="mt-1 text-sm text-muted">{INTENT_COPY[intent] ?? ""}</p>
                  </div>
                  <Badge tone={statusTone(current.status)} dot>
                    {current.status}
                  </Badge>
                </div>
                <div className="mt-5 grid grid-cols-3 gap-3 text-center">
                  <Mini label="paths" value={current.paths ?? "-"} />
                  <Mini label="obligations" value={current.obligations ?? "-"} />
                  <Mini
                    label="held-out exact"
                    value={current.evaluation ? `${current.evaluation.skill_exact}/${current.evaluation.tasks}` : "-"}
                    note={current.evaluation ? `agent ${current.evaluation.agent_exact}/${current.evaluation.tasks}` : undefined}
                  />
                </div>
                <div className="mt-5 space-y-1.5">
                  {versions.map((v) => (
                    <Link
                      key={v.id}
                      href={`/skills/${v.id}`}
                      className="group flex items-center justify-between rounded-lg border border-line bg-ink-900/50 px-3 py-2 text-sm transition hover:border-line-strong"
                    >
                      <span className="font-mono text-xs">{v.id}</span>
                      <span className="flex items-center gap-2 text-xs text-muted">
                        {v.rounds} round{v.rounds === 1 ? "" : "s"} · {modelName(v.synthesized_by)}
                        <Badge tone={statusTone(v.status)}>{v.status}</Badge>
                        <ArrowUpRight className="size-3.5 opacity-0 transition group-hover:opacity-100" />
                      </span>
                    </Link>
                  ))}
                </div>
              </Card>
            </motion.div>
          );
        })}
      </div>

      {ablation.length > 0 && (
        <section className="mt-16">
          <Kicker>
            <FlaskConical className="size-3.5 text-agent" /> Ablation · never deployed
          </Kicker>
          <h2 className="mt-3 text-xl font-semibold tracking-tight md:text-2xl">
            With the policy hidden, the prover does the teaching.
          </h2>
          <p className="mt-2 max-w-2xl text-sm text-muted">
            The same compiler on the same recorded runs, but the model never sees the written policy.
            It has to infer the rules from the logs. Where its draft breaks a rule, Z3 finds the inputs
            that show it, and those counterexamples go back to the model.
          </p>
          <div className="mt-6 grid gap-3 md:grid-cols-2">
            {ablation.map((s) => (
              <Link
                key={s.id}
                href={`/skills/${s.id}`}
                className="group rounded-2xl border border-line bg-ink-900/50 p-4 transition hover:border-line-strong"
              >
                <div className="flex items-center justify-between gap-3">
                  <span className="font-mono text-sm">{s.intent}</span>
                  <span className="flex items-center gap-2 text-xs text-muted">
                    {modelName(s.synthesized_by)}
                    <ArrowUpRight className="size-3.5 opacity-0 transition group-hover:opacity-100" />
                  </span>
                </div>
                <div className="mt-3 flex flex-wrap items-center gap-1.5">
                  {s.history.map((h, i) => (
                    <span key={i} className="flex items-center gap-1.5">
                      {i > 0 && <ArrowRight className="size-3 text-faint" />}
                      <Badge tone={statusTone(h.verdict)}>
                        round {i + 1}: {h.verdict}
                      </Badge>
                    </span>
                  ))}
                </div>
                {s.history.some((h) => h.rules.length > 0) && (
                  <p className="mt-2 text-xs text-muted">
                    Counterexamples for{" "}
                    {[...new Set(s.history.flatMap((h) => h.rules))].map((rule, i) => (
                      <span key={rule}>
                        {i > 0 && ", "}
                        <span className="font-mono text-blocked">{rule}</span>
                      </span>
                    ))}
                  </p>
                )}
                {s.evaluation && (
                  <p className="mt-2 text-xs text-faint">
                    held-out {s.evaluation.skill_exact}/{s.evaluation.tasks} · agent {s.evaluation.agent_exact}/
                    {s.evaluation.tasks}
                  </p>
                )}
              </Link>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function Mini({ label, value, note }: { label: string; value: React.ReactNode; note?: string }) {
  return (
    <div className="rounded-xl bg-ink-900/70 px-2 py-3 ring-1 ring-inset ring-line">
      <div className="font-mono text-lg font-semibold">{value}</div>
      <div className="text-[10px] uppercase tracking-wider text-faint">{label}</div>
      {note && <div className="mt-0.5 text-[10px] text-muted">{note}</div>}
    </div>
  );
}
