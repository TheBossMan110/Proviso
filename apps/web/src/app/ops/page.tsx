"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { AnimatePresence, motion } from "motion/react";
import { Activity, Cpu, Mail, OctagonX, RotateCcw, ShieldCheck, Undo2, X } from "lucide-react";
import { Timeline, type TimelineData } from "@/components/timeline";
import { Badge, Button, Card, CardHeader, Empty, Skeleton, Spinner, statusTone } from "@/components/ui";
import { api } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { ago, cn, ms } from "@/lib/format";
import type { Email, PathStats, RequestDetail, RequestRow, Stats } from "@/lib/types";

export default function OpsPage() {
  const router = useRouter();
  const { user, ready } = useSession();
  const [stats, setStats] = useState<Stats | null>(null);
  const [requests, setRequests] = useState<RequestRow[] | null>(null);
  const [outbox, setOutbox] = useState<Email[] | null>(null);
  const [selected, setSelected] = useState<RequestDetail | null>(null);
  const [resetting, setResetting] = useState(false);

  useEffect(() => {
    if (ready && !user) router.replace("/signin?next=/ops");
    if (ready && user?.role === "customer") router.replace("/support");
  }, [ready, user, router]);

  const load = useCallback(async () => {
    const [s, r, o] = await Promise.all([
      api<Stats>("/api/ops/stats"),
      api<RequestRow[]>("/api/ops/requests?limit=60"),
      api<Email[]>("/api/ops/outbox"),
    ]);
    setStats(s);
    setRequests(r);
    setOutbox(o);
  }, []);

  useEffect(() => {
    if (user?.role !== "operator") return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- live dashboard polling
    void load().catch(() => undefined);
    const timer = setInterval(() => void load().catch(() => undefined), 4000);
    return () => clearInterval(timer);
  }, [user, load]);

  async function open(id: string) {
    setSelected(await api<RequestDetail>(`/api/requests/${id}`));
  }

  async function reset() {
    if (!window.confirm("Reset the demo world? Every account gets fresh orders. History stays.")) return;
    setResetting(true);
    try {
      await api("/api/ops/reset", { method: "POST" });
      await load();
    } finally {
      setResetting(false);
    }
  }

  if (!ready || user?.role !== "operator") {
    return (
      <div className="flex justify-center py-32">
        <Spinner className="size-6" />
      </div>
    );
  }

  const compiled = stats?.paths.compiled;
  const agent = stats?.paths.agent;
  const total = (compiled?.requests ?? 0) + (agent?.requests ?? 0);
  const share = total ? (compiled?.requests ?? 0) / total : 0;

  return (
    <div className="mx-auto max-w-7xl px-4 py-8 md:px-6">
      <div className="flex flex-col gap-4 pb-6 md:flex-row md:items-end md:justify-between">
        <div>
          <div className="flex items-center gap-2 text-xs text-muted">
            <span className="size-1.5 rounded-full bg-proved animate-pulse-soft" /> Live · policy{" "}
            <span className="font-mono">{stats?.policy ?? "…"}</span>
          </div>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight md:text-3xl">Operations</h1>
        </div>
        <Button variant="secondary" onClick={reset} loading={resetting}>
          <RotateCcw className="size-4" /> Reset demo world
        </Button>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile
          icon={<ShieldCheck className="size-4" />}
          tone="proved"
          label="Served by proved skills"
          value={stats ? (total ? `${Math.round(share * 100)}%` : "–") : "…"}
          note={`${compiled?.requests ?? 0} of ${total} requests`}
        />
        <Tile
          icon={<Cpu className="size-4" />}
          tone="agent"
          label="Model calls per request"
          value={stats ? `${side(compiled, (s) => s.avg_calls.toFixed(1))} vs ${side(agent, (s) => s.avg_calls.toFixed(1))}` : "…"}
          note="proved skill vs agent"
        />
        <Tile
          icon={<Activity className="size-4" />}
          tone="info"
          label="Mean latency"
          value={stats ? `${side(compiled, (s) => ms(s.avg_latency_ms))} vs ${side(agent, (s) => ms(s.avg_latency_ms))}` : "…"}
          note="proved skill vs agent"
        />
        <Tile
          icon={<OctagonX className="size-4" />}
          tone="blocked"
          label="Unsafe actions blocked"
          value={stats ? String((compiled?.blocked_actions ?? 0) + (agent?.blocked_actions ?? 0)) : "…"}
          note={`${stats?.fallbacks ?? 0} skill fallbacks · 0 unsafe commits`}
        />
      </div>

      <div className="mt-5 grid gap-5 lg:grid-cols-[1.4fr_1fr]">
        <Card className="overflow-hidden">
          <CardHeader icon={<Activity className="size-4" />} title="Requests" subtitle="Click one to see its full trace" />
          {!requests && <div className="space-y-2 p-4">{Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-12" />)}</div>}
          {requests?.length === 0 && (
            <Empty title="No requests yet">Sign in as a guest customer in another window and ask for something.</Empty>
          )}
          <ul className="divide-y divide-line">
            <AnimatePresence initial={false}>
              {requests?.map((r) => (
                <motion.li key={r.id} layout initial={{ opacity: 0, backgroundColor: "rgba(52,211,153,0.08)" }} animate={{ opacity: 1, backgroundColor: "rgba(0,0,0,0)" }} transition={{ duration: 1.2 }}>
                  <button onClick={() => open(r.id)} className="flex w-full items-center gap-3 px-5 py-3 text-left transition hover:bg-white/[0.03]">
                    <span className={cn("grid size-7 shrink-0 place-items-center rounded-lg ring-1 ring-inset", r.path === "compiled" ? "bg-proved-soft text-proved ring-proved/30" : "bg-agent-soft text-agent ring-agent/30")}>
                      {r.path === "compiled" ? <ShieldCheck className="size-3.5" /> : <Cpu className="size-3.5" />}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm">{r.message}</div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11px] text-faint">
                        <span className="font-mono">{r.customer_id}</span>
                        <span>{r.skill_id ?? (r.intent ? `agent · ${r.intent}` : "agent")}</span>
                        {r.fallback_reason && (
                          <span className="flex items-center gap-1 text-agent">
                            <Undo2 className="size-3" /> fallback
                          </span>
                        )}
                        <span>{ago(r.created_at)}</span>
                      </div>
                    </div>
                    {r.blocked > 0 && <Badge tone="blocked">{r.blocked} blocked</Badge>}
                    <Badge tone={r.committed ? "proved" : statusTone(r.status)}>{r.committed ? "committed" : r.status}</Badge>
                    <span className="hidden w-24 text-right font-mono text-[11px] text-faint sm:block">
                      {r.calls} call{r.calls === 1 ? "" : "s"} · {ms(r.latency_ms)}
                    </span>
                  </button>
                </motion.li>
              ))}
            </AnimatePresence>
          </ul>
        </Card>

        <Card className="h-fit overflow-hidden">
          <CardHeader
            icon={<Mail className="size-4" />}
            title="Outbox"
            subtitle="Side effects leave after commit, once each, keyed by transaction"
          />
          <ul className="divide-y divide-line">
            {outbox?.length === 0 && <Empty title="Nothing sent yet" />}
            {outbox?.slice(0, 25).map((item) => (
              <li key={item.id} className="px-5 py-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm">{item.subject}</span>
                  <Badge tone={statusTone(item.status)}>{item.status === "sent" ? "delivered" : item.status}</Badge>
                </div>
                <div className="mt-0.5 truncate font-mono text-[10px] text-faint">
                  {item.customer_id} · {item.idempotency_key}
                  {item.last_error ? ` · ${item.last_error}` : ""}
                </div>
              </li>
            ))}
          </ul>
        </Card>
      </div>

      <AnimatePresence>
        {selected && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 flex justify-end bg-ink-950/60 backdrop-blur-sm"
            onClick={() => setSelected(null)}
          >
            <motion.aside
              initial={{ x: 40, opacity: 0 }}
              animate={{ x: 0, opacity: 1 }}
              exit={{ x: 40, opacity: 0 }}
              transition={{ type: "spring", damping: 30, stiffness: 300 }}
              onClick={(e) => e.stopPropagation()}
              className="h-full w-full max-w-xl overflow-y-auto border-l border-line bg-ink-900 p-6 scrollbar-thin"
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="font-mono text-xs text-faint">{selected.id}</div>
                  <h2 className="mt-1 text-lg font-semibold">{selected.message}</h2>
                  <div className="mt-1 text-xs text-muted">
                    {selected.customer_id} · policy {selected.policy_version} · {ago(selected.created_at)}
                  </div>
                </div>
                <Button variant="ghost" size="sm" onClick={() => setSelected(null)} aria-label="Close">
                  <X className="size-4" />
                </Button>
              </div>
              <div className="mt-6 rounded-2xl border border-line bg-ink-950/40 p-4">
                <Timeline data={toTimeline(selected)} />
              </div>
              {selected.final_message && (
                <div className="mt-4 rounded-2xl bg-white/[0.05] px-4 py-3 text-sm ring-1 ring-inset ring-line">
                  {selected.final_message}
                </div>
              )}
            </motion.aside>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/** A per-path figure, or a dash while that path has served nothing. */
function side(stats: PathStats | undefined, show: (s: PathStats) => string): string {
  return stats && stats.requests > 0 ? show(stats) : "–";
}

function toTimeline(detail: RequestDetail): TimelineData {
  const routeStep = detail.trace.steps.find((s) => s.kind === "llm" && s.finish_reason === "route");
  return {
    route: detail.route
      ? {
          ...detail.route,
          model: routeStep && routeStep.kind === "llm" ? routeStep.model : null,
          latency_ms: routeStep?.latency_ms ?? 0,
        }
      : undefined,
    path: { path: detail.path, skill_id: detail.skill_id, reason: detail.route?.intent === "other" ? "other" : undefined },
    fallback: detail.fallback_reason ? { skill_id: "", reason: detail.fallback_reason } : undefined,
    steps: detail.trace.steps,
    done: { ...detail, blocked: [], route: detail.route },
  };
}

function Tile({
  icon,
  tone,
  label,
  value,
  note,
}: {
  icon: React.ReactNode;
  tone: "proved" | "agent" | "info" | "blocked";
  label: string;
  value: string;
  note: string;
}) {
  const colors = {
    proved: "text-proved bg-proved-soft",
    agent: "text-agent bg-agent-soft",
    info: "text-info bg-info-soft",
    blocked: "text-blocked bg-blocked-soft",
  }[tone];
  return (
    <Card className="p-4">
      <div className="flex items-center gap-2 text-xs text-muted">
        <span className={cn("grid size-6 place-items-center rounded-md", colors)}>{icon}</span>
        {label}
      </div>
      <div className="mt-3 font-mono text-xl font-semibold tracking-tight">{value}</div>
      <div className="mt-0.5 text-[11px] text-faint">{note}</div>
    </Card>
  );
}
