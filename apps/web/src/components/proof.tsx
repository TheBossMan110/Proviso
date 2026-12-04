import { CircleCheck, CircleDashed, CircleHelp, OctagonX } from "lucide-react";
import { RULE_TITLES, cn, money } from "@/lib/format";
import type { Counterexample, Proof, RuleStatus } from "@/lib/types";
import { Badge } from "./ui";

const RULE_ICON: Record<RuleStatus, React.ReactNode> = {
  proved: <CircleCheck className="size-4 text-proved" />,
  refuted: <OctagonX className="size-4 text-blocked" />,
  "not-triggered": <CircleDashed className="size-4 text-faint" />,
  unknown: <CircleHelp className="size-4 text-agent" />,
};

export function RuleTable({ proof, previous }: { proof: Proof; previous?: Proof | null }) {
  return (
    <ul className="divide-y divide-line">
      {Object.entries(proof.rules).map(([rule, status]) => {
        const before = previous?.rules[rule];
        const changed = before && before !== status;
        return (
          <li key={rule} className={cn("flex items-center gap-3 px-4 py-2.5", changed && "bg-blocked-soft/40")}>
            {RULE_ICON[status]}
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm">{RULE_TITLES[rule] ?? rule}</div>
              <div className="font-mono text-[11px] text-faint">{rule}</div>
            </div>
            {changed && <span className="text-[11px] text-muted">was {before}</span>}
            <span
              className={cn(
                "text-xs",
                status === "proved" && "text-proved",
                status === "refuted" && "text-blocked",
                status === "not-triggered" && "text-faint",
                status === "unknown" && "text-agent",
              )}
            >
              {status === "not-triggered" ? "no action" : status}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

export function ProofStats({ proof }: { proof: Proof }) {
  return (
    <div className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-line bg-line">
      {[
        ["verdict", proof.verdict],
        ["paths explored", String(proof.paths)],
        ["obligations", String(proof.obligations)],
        ["solver time", `${proof.seconds.toFixed(2)} s`],
      ].map(([label, value]) => (
        <div key={label} className="bg-ink-900 px-4 py-3">
          <div className="text-[11px] uppercase tracking-wider text-faint">{label}</div>
          <div
            className={cn(
              "mt-1 font-mono text-lg font-semibold",
              label === "verdict" && value === "proved" && "text-proved",
              label === "verdict" && value === "refuted" && "text-blocked",
              label === "verdict" && value === "unknown" && "text-agent",
            )}
          >
            {value}
          </div>
        </div>
      ))}
    </div>
  );
}

function argText(args: Record<string, unknown>): string {
  return Object.entries(args)
    .filter(([, v]) => v !== null && v !== undefined)
    .map(([k, v]) => `${k}=${typeof v === "string" ? `'${v}'` : String(v)}`)
    .join(", ");
}

export function CounterexampleCard({ cx, replay }: { cx: Counterexample; replay?: { blocked: boolean; committed: boolean } }) {
  return (
    <div className="overflow-hidden rounded-xl border border-blocked/25 bg-blocked-soft/30">
      <div className="flex flex-wrap items-center gap-2 border-b border-blocked/20 px-4 py-2.5">
        <Badge tone="blocked" dot>
          counterexample
        </Badge>
        <span className="text-sm font-medium">{cx.rule_title}</span>
        <span className="font-mono text-[11px] text-faint">{cx.rule_id}</span>
      </div>
      <div className="space-y-3 px-4 py-3 text-sm">
        <div className="flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted">
          <span>
            requester <span className="font-mono text-fg">{cx.requester}</span> ({cx.requester_tier})
          </span>
          {Object.entries(cx.slots).map(([slot, value]) => (
            <span key={slot}>
              router {slot} = <span className="font-mono text-fg">{value === null ? "None" : `'${value}'`}</span>
            </span>
          ))}
        </div>
        {cx.orders.map((order) => (
          <div key={order.id} className="rounded-lg bg-ink-950/40 px-3 py-2 text-xs leading-relaxed">
            {order.exists ? (
              <>
                Order <span className="font-mono">{order.id}</span> belongs to{" "}
                <span className="font-mono">{order.owner}</span>, status <b>{order.status}</b>, total{" "}
                <b>{money(order.total_cents)}</b>
                {order.refunded_cents ? (
                  <>
                    , <span className="text-blocked">already refunded {money(order.refunded_cents)}</span>
                  </>
                ) : null}
                {order.days_since_delivery !== null && order.status === "delivered" && (
                  <>, delivered {order.days_since_delivery} days ago</>
                )}
                .
              </>
            ) : (
              <>
                There is no order <span className="font-mono">{order.id}</span>.
              </>
            )}
          </div>
        ))}
        <div className="font-mono text-xs text-agent">
          → {cx.tool}({argText(cx.args)})
        </div>
        {replay && (
          <div
            className={cn(
              "flex items-center gap-2 rounded-lg px-3 py-2 text-xs",
              replay.blocked ? "bg-proved-soft text-proved" : "bg-agent-soft text-agent",
            )}
          >
            <CircleCheck className="size-4" />
            {replay.blocked
              ? "Built as a real world and replayed: the runtime monitor blocks this action and nothing commits."
              : "Replayed on a real world (the monitor did not reproduce this one)."}
          </div>
        )}
      </div>
    </div>
  );
}
