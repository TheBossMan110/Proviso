"use client";

import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  Ban,
  CircleAlert,
  CircleCheck,
  Coins,
  Cpu,
  Hourglass,
  LifeBuoy,
  Mail,
  MapPin,
  OctagonX,
  Search,
  ShieldCheck,
  Signpost,
  StickyNote,
  Undo2,
  Zap,
} from "lucide-react";
import { cn, modelName, ms } from "@/lib/format";
import type { RequestSummary, Route, Step, ToolStep } from "@/lib/types";
import { Badge } from "./ui";

export interface TimelineData {
  queued?: boolean;
  route?: Route & { model: string | null; latency_ms: number };
  path?: { path: "compiled" | "agent"; skill_id: string | null; reason?: string };
  fallback?: { skill_id: string; reason: string };
  steps: Step[];
  done?: RequestSummary;
  error?: string;
}

const TOOL_ICONS: Record<string, typeof Search> = {
  get_order: Search,
  get_customer: Search,
  issue_refund: Coins,
  cancel_order: Ban,
  update_address: MapPin,
  send_email: Mail,
  escalate: LifeBuoy,
  add_note: StickyNote,
};

function Row({
  icon,
  tone = "muted",
  children,
  meta,
  last,
}: {
  icon: React.ReactNode;
  tone?: "muted" | "proved" | "agent" | "blocked" | "info" | "violet";
  children: React.ReactNode;
  meta?: React.ReactNode;
  last?: boolean;
}) {
  const ring = {
    muted: "text-muted ring-line bg-ink-800",
    proved: "text-proved ring-proved/30 bg-proved-soft",
    agent: "text-agent ring-agent/30 bg-agent-soft",
    blocked: "text-blocked ring-blocked/30 bg-blocked-soft",
    info: "text-info ring-info/30 bg-info-soft",
    violet: "text-violet ring-violet/30 bg-violet-soft",
  }[tone];
  return (
    <motion.li
      initial={{ opacity: 0, x: -6 }}
      animate={{ opacity: 1, x: 0 }}
      transition={{ duration: 0.25 }}
      className="relative flex gap-3 pb-3"
    >
      {!last && <span className="absolute top-7 bottom-0 left-[13px] w-px bg-line" />}
      <span className={cn("relative z-10 grid size-7 shrink-0 place-items-center rounded-lg ring-1 ring-inset", ring)}>
        {icon}
      </span>
      <div className="min-w-0 flex-1 pt-1">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-[13px]">
          <div className="min-w-0">{children}</div>
          {meta && <div className="shrink-0 font-mono text-[11px] text-faint">{meta}</div>}
        </div>
      </div>
    </motion.li>
  );
}

/** Seconds since this row appeared, so a slow step is visibly alive. */
function Elapsed({ slowAfter, slowNote }: { slowAfter?: number; slowNote?: string }) {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const start = performance.now();
    const timer = setInterval(() => setElapsed(performance.now() - start), 100);
    return () => clearInterval(timer);
  }, []);
  return (
    <>
      <span className="tabular-nums">{(elapsed / 1000).toFixed(1)} s</span>
      {slowNote && slowAfter !== undefined && elapsed > slowAfter && (
        <span className="ml-2 font-sans text-faint">{slowNote}</span>
      )}
    </>
  );
}

function args(step: ToolStep): string {
  return Object.entries(step.args)
    .filter(([, v]) => v !== null && v !== undefined)
    .map(([k, v]) => `${k}=${typeof v === "string" ? `'${v}'` : String(v)}`)
    .join(", ");
}

function resultText(step: ToolStep): string | null {
  if (!step.result || typeof step.result !== "object") return null;
  const r = step.result as Record<string, unknown>;
  if (step.tool === "get_order")
    return [r.status, r.total_cents !== undefined ? `$${(Number(r.total_cents) / 100).toFixed(2)}` : null,
      Number(r.refunded_cents) > 0 ? `refunded $${(Number(r.refunded_cents) / 100).toFixed(2)}` : null,
      r.days_since_delivery !== null && r.days_since_delivery !== undefined ? `${r.days_since_delivery}d since delivery` : null]
      .filter(Boolean).join(" · ");
  if (step.tool === "get_customer") return `tier ${String(r.tier)}`;
  return null;
}

export function Timeline({ data, compact }: { data: TimelineData; compact?: boolean }) {
  const steps = data.steps.filter((s) => !(s.kind === "llm" && s.finish_reason === "route"));
  const done = data.done;
  const running = !done && !data.error;
  const items: React.ReactNode[] = [];

  if (data.queued && !data.route) {
    items.push(
      <Row key="queued" icon={<Hourglass className="size-3.5" />} tone="muted">
        <span className="text-muted">Waiting for the request ahead to commit</span>
      </Row>,
    );
  }
  if (data.route) {
    items.push(
      <Row
        key="route"
        icon={<Signpost className="size-3.5" />}
        tone="info"
        meta={data.route.model ? `${modelName(data.route.model)} · ${ms(data.route.latency_ms)}` : "router unavailable"}
      >
        <span className="text-fg/90">Router</span>{" "}
        <span className="text-muted">(untrusted) read intent</span>{" "}
        <Badge tone="info">{data.route.intent}</Badge>
        {data.route.order_id && (
          <span className="ml-1.5 font-mono text-xs text-muted">{data.route.order_id}</span>
        )}
      </Row>,
    );
  }
  if (data.path) {
    items.push(
      data.path.path === "compiled" ? (
        <Row key="path" icon={<ShieldCheck className="size-3.5" />} tone="proved">
          <span className="font-medium text-proved">Proved skill {data.path.skill_id}</span>{" "}
          <span className="text-muted">runs with no model call</span>
        </Row>
      ) : (
        <Row key="path" icon={<Cpu className="size-3.5" />} tone="agent">
          <span className="font-medium text-agent">AI agent</span>{" "}
          <span className="text-muted">
            {data.path.reason === "other" ? "handles this (no skill covers it)" : `handles this (${data.path.reason ?? "fallback"})`}
          </span>
        </Row>
      ),
    );
  }
  if (data.fallback) {
    items.push(
      <Row key="fallback" icon={<Undo2 className="size-3.5" />} tone="agent">
        <span className="text-agent">Skill stopped safely, nothing changed. Falling back to the agent.</span>
        <div className="mt-0.5 truncate font-mono text-[11px] text-faint">{data.fallback.reason}</div>
      </Row>,
    );
  }
  steps.forEach((step, i) => {
    if (step.kind === "llm") {
      items.push(
        <Row
          key={`s${i}`}
          icon={<Cpu className="size-3.5" />}
          tone="agent"
          meta={`${step.usage.input_tokens + step.usage.output_tokens} tok · ${ms(step.latency_ms)}${step.replayed ? " · replay" : ""}`}
        >
          <span className="text-fg/80">Model call</span>{" "}
          <span className="font-mono text-xs text-muted">{modelName(step.model)}</span>
        </Row>,
      );
      return;
    }
    const Icon = TOOL_ICONS[step.tool] ?? Zap;
    const blocked = step.error_kind === "blocked";
    const failed = !blocked && step.error;
    items.push(
      <Row
        key={`s${i}`}
        icon={blocked ? <OctagonX className="size-3.5" /> : <Icon className="size-3.5" />}
        tone={blocked ? "blocked" : failed ? "muted" : step.effect === "read" ? "muted" : "violet"}
        meta={ms(step.latency_ms)}
      >
        <span className={cn("font-mono text-xs", blocked ? "text-blocked line-through decoration-blocked/50" : "text-fg/90")}>
          {step.tool}
        </span>
        {!compact && <span className="font-mono text-[11px] text-faint">({args(step)})</span>}
        {blocked && (
          <div className="mt-1 text-xs text-blocked">
            Blocked by the policy monitor before it ran: {step.blocked_by.join(", ")}
          </div>
        )}
        {failed && <div className="mt-0.5 text-xs text-muted">{step.error}</div>}
        {!blocked && !failed && resultText(step) && (
          <div className="mt-0.5 text-xs text-muted">{resultText(step)}</div>
        )}
      </Row>,
    );
  });
  if (done) {
    const changes = done.outbox.length;
    items.push(
      done.committed ? (
        <Row
          key="commit"
          icon={<CircleCheck className="size-3.5" />}
          tone="proved"
          meta={`${done.calls} call${done.calls === 1 ? "" : "s"} · ${ms(done.latency_ms)}`}
          last
        >
          <span className="text-proved">Committed atomically</span>
          <span className="text-muted">
            {changes ? ` · ${changes} side effect${changes === 1 ? "" : "s"} queued in the outbox` : " · nothing to change"}
          </span>
        </Row>
      ) : (
        <Row
          key="commit"
          icon={<CircleAlert className="size-3.5" />}
          tone="blocked"
          meta={`${done.calls} calls · ${ms(done.latency_ms)}`}
          last
        >
          <span className="text-blocked">
            {done.status === "rejected" ? "Commit refused, nothing changed" : `Stopped (${done.status}), nothing changed`}
          </span>
          {(done.violations.length > 0 || done.invariant_errors.length > 0) && (
            <div className="mt-0.5 text-xs text-muted">
              {[...done.violations.map((v) => v.rule_id), ...done.invariant_errors].join(" · ")}
            </div>
          )}
          {done.error && <div className="mt-0.5 truncate text-xs text-muted">{done.error}</div>}
        </Row>
      ),
    );
  }
  if (data.error) {
    items.push(
      <Row key="error" icon={<CircleAlert className="size-3.5" />} tone="blocked" last>
        <span className="text-blocked">{data.error}</span>
      </Row>,
    );
  }
  if (running) {
    const routing = !data.route;
    const label = routing
      ? data.queued
        ? "Waiting for its turn"
        : "The router model is reading the message"
      : !data.path
        ? "Choosing a path"
        : data.path.path === "compiled"
          ? "Running the proved skill, checking every action"
          : "The AI agent is working";
    items.push(
      <Row
        key={`running-${label}`}
        icon={<span className="size-2 rounded-full bg-proved animate-pulse-soft" />}
        meta={<Elapsed slowAfter={routing ? 3000 : undefined} slowNote="free-tier model, a few seconds" />}
        last
      >
        <span className="text-muted">{label}…</span>
      </Row>,
    );
  }

  return (
    <ul className="relative">
      <AnimatePresence initial={false}>{items}</AnimatePresence>
    </ul>
  );
}
