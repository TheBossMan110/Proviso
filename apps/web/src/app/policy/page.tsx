"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowRight, BookOpenText, RotateCcw, ScrollText, ShieldCheck, SlidersHorizontal } from "lucide-react";
import { CounterexampleCard } from "@/components/proof";
import { Badge, Button, Card, CardHeader, Kicker, PageHeader, Skeleton, Spinner, statusTone } from "@/components/ui";
import { api } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { cn, money } from "@/lib/format";
import type { PolicyInfo, PolicyParams, SkillReview } from "@/lib/types";

const DEFAULTS: PolicyParams = { standard_window_days: 30, gold_window_days: 60, refund_limit_cents: 20000 };

export default function PolicyPage() {
  const { user } = useSession();
  const [policy, setPolicy] = useState<PolicyInfo | null>(null);
  const [params, setParams] = useState<PolicyParams>(DEFAULTS);
  const [reviews, setReviews] = useState<SkillReview[] | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [applying, setApplying] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function load() {
    const info = await api<PolicyInfo>("/api/policy");
    setPolicy(info);
    setParams(info.params);
  }

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial load
    void load().catch(() => undefined);
  }, []);

  const changed = useMemo(
    () => policy !== null && JSON.stringify(policy.params) !== JSON.stringify(params),
    [policy, params],
  );

  // Re-prove as the operator drags: debounced, so Z3 runs once the values settle.
  useEffect(() => {
    if (!user || !policy) return;
    const timer = setTimeout(async () => {
      setPreviewing(true);
      try {
        setReviews(await api<SkillReview[]>("/api/policy/preview", { method: "POST", body: params }));
      } catch {
        setReviews(null);
      } finally {
        setPreviewing(false);
      }
    }, 450);
    return () => clearTimeout(timer);
  }, [params, user, policy]);

  async function apply(next: PolicyParams) {
    setApplying(true);
    setMessage(null);
    try {
      const result = await api<SkillReview[]>("/api/policy", { method: "PUT", body: next });
      setReviews(result);
      const demoted = result.filter((r) => r.after === "demoted").length;
      setMessage(
        demoted
          ? `Policy applied. ${demoted} skill${demoted === 1 ? "" : "s"} demoted: those requests now go to the AI agent.`
          : "Policy applied. Every skill still proves.",
      );
      await load();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Could not apply the policy");
    } finally {
      setApplying(false);
    }
  }

  return (
    <div className="mx-auto max-w-7xl px-4 py-10 md:px-6">
      <PageHeader
        kicker={
          <Kicker>
            <SlidersHorizontal className="size-3.5" /> Policy as code
            {policy && <span className="font-mono text-faint">{policy.version}</span>}
          </Kicker>
        }
        title="Change the rules. Watch every skill re-prove."
      >
        The written policy and the formal spec come from the same parameters. Move a limit and
        Proviso re-runs the proofs for every active skill against the new spec. A skill that no
        longer proves is demoted, with the exact input that breaks it.
      </PageHeader>

      <div className="grid gap-5 lg:grid-cols-[380px_1fr]">
        <div className="space-y-5">
          <Card>
            <CardHeader icon={<SlidersHorizontal className="size-4" />} title="Refund policy" />
            <div className="space-y-6 px-5 pb-5">
              <Slider
                label="Refund window, standard customers"
                value={params.standard_window_days}
                min={1}
                max={90}
                unit="days"
                onChange={(v) => setParams({ ...params, standard_window_days: v })}
              />
              <Slider
                label="Refund window, gold customers"
                value={params.gold_window_days}
                min={1}
                max={120}
                unit="days"
                onChange={(v) => setParams({ ...params, gold_window_days: v })}
              />
              <Slider
                label="Automatic refund limit"
                value={params.refund_limit_cents / 100}
                min={10}
                max={500}
                step={10}
                unit="$"
                onChange={(v) => setParams({ ...params, refund_limit_cents: v * 100 })}
              />
            </div>
            <div className="flex items-center gap-2 border-t border-line px-5 py-4">
              {user?.role === "operator" ? (
                <>
                  <Button onClick={() => apply(params)} loading={applying} disabled={!changed}>
                    Apply policy <ArrowRight className="size-4" />
                  </Button>
                  <Button
                    variant="ghost"
                    onClick={() => {
                      setParams(DEFAULTS);
                      void apply(DEFAULTS);
                    }}
                    disabled={applying}
                  >
                    <RotateCcw className="size-4" /> Defaults
                  </Button>
                </>
              ) : user ? (
                <p className="text-xs text-muted">Previewing as a customer. Operators can apply changes.</p>
              ) : (
                <p className="text-xs text-muted">
                  <Link href="/signin?next=/policy" className="text-proved">
                    Sign in
                  </Link>{" "}
                  to preview how a change affects every proof.
                </p>
              )}
            </div>
            {message && <p className="border-t border-line px-5 py-3 text-xs text-muted">{message}</p>}
          </Card>

          <Card>
            <CardHeader icon={<BookOpenText className="size-4" />} title="Written policy" subtitle="What the AI agent reads" />
            <div className="max-h-96 overflow-y-auto px-5 pb-5 text-[13px] leading-relaxed text-muted scrollbar-thin">
              {policy ? <PolicyText text={policy.text} /> : <Skeleton className="h-40" />}
            </div>
          </Card>
        </div>

        <div className="space-y-4">
          <div className="flex items-center gap-2 text-sm text-muted">
            <ShieldCheck className="size-4 text-proved" />
            Skills under {changed ? "the proposed" : "the current"} policy
            {previewing && <Spinner />}
          </div>
          {!user && (
            <Card className="p-6 text-sm text-muted">
              Sign in (any account) to run the live re-proof.
            </Card>
          )}
          {user && !reviews && <Skeleton className="h-48" />}
          <AnimatePresence mode="popLayout">
            {reviews?.map((review) => (
              <motion.div key={review.skill_id} layout initial={{ opacity: 0 }} animate={{ opacity: 1 }}>
                <Card className={cn("overflow-hidden", review.after === "demoted" && "ring-1 ring-blocked/40")}>
                  <div className="flex flex-wrap items-center gap-3 px-5 py-4">
                    <Link href={`/skills/${review.skill_id}`} className="font-mono text-sm font-semibold hover:underline">
                      {review.skill_id}
                    </Link>
                    <Badge tone={statusTone(review.before)}>{review.before}</Badge>
                    <ArrowRight className="size-3.5 text-faint" />
                    <Badge tone={statusTone(review.after)} dot>
                      {review.after}
                    </Badge>
                    <span className="ml-auto font-mono text-[11px] text-faint">
                      {review.proof.paths} paths · {review.proof.obligations} obligations · {review.proof.seconds.toFixed(2)} s
                    </span>
                  </div>
                  {review.proof.counterexamples.length > 0 && (
                    <div className="space-y-2 border-t border-line p-4">
                      {review.proof.counterexamples.map((cx) => (
                        <CounterexampleCard key={cx.rule_id} cx={cx} />
                      ))}
                    </div>
                  )}
                </Card>
              </motion.div>
            ))}
          </AnimatePresence>
          {policy && (
            <Card>
              <CardHeader icon={<ScrollText className="size-4" />} title={`The formal spec: ${policy.rules.length} rules`} />
              <div className="grid gap-px border-t border-line bg-line sm:grid-cols-2">
                {policy.rules.map((rule) => (
                  <div key={rule.id} className="bg-ink-900 px-4 py-3">
                    <div className="text-sm">{rule.title}</div>
                    <div className="mt-0.5 font-mono text-[11px] text-faint">
                      {rule.id} · {rule.check === "commit" ? "checked at commit" : "checked before each action"}
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}

function Slider({
  label,
  value,
  min,
  max,
  step = 1,
  unit,
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  unit: string;
  onChange: (v: number) => void;
}) {
  return (
    <label className="block">
      <div className="flex items-baseline justify-between text-sm">
        <span className="text-muted">{label}</span>
        <span className="font-mono font-semibold">
          {unit === "$" ? money(value * 100) : `${value} ${unit}`}
        </span>
      </div>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="mt-3 w-full accent-emerald-400"
      />
    </label>
  );
}

function PolicyText({ text }: { text: string }) {
  return (
    <div className="space-y-3">
      {text
        .split("\n")
        .filter((line) => line.trim())
        .map((line, i) => {
          const heading = line.startsWith("#");
          const clean = line.replace(/^#+\s*/, "").replace(/\*\*/g, "").replace(/`/g, "");
          return (
            <p key={i} className={cn(heading && "font-semibold text-fg", line.trim().startsWith("-") && "pl-3")}>
              {clean}
            </p>
          );
        })}
    </div>
  );
}
