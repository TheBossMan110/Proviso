import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

export function money(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return "-";
  return `$${(cents / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function ms(value: number | null | undefined): string {
  if (value === null || value === undefined) return "-";
  if (value < 1) return "<1 ms";
  if (value < 1000) return `${Math.round(value)} ms`;
  return `${(value / 1000).toFixed(value < 10_000 ? 1 : 0)} s`;
}

export function compact(value: number): string {
  return value.toLocaleString("en-US", { maximumFractionDigits: 1, notation: value >= 10_000 ? "compact" : "standard" });
}

export function ago(iso: string): string {
  const then = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`).getTime();
  const seconds = Math.max(0, Math.round((Date.now() - then) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  if (seconds < 86_400) return `${Math.round(seconds / 3600)}h ago`;
  return `${Math.round(seconds / 86_400)}d ago`;
}

/** "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free" -> "nemotron-3-ultra-550b-a55b" */
export function modelName(ref: string): string {
  const id = ref.includes(":") ? ref.slice(ref.indexOf(":") + 1) : ref;
  return id.replace(/:free$/, "").split("/").pop() ?? id;
}

export function pct(change: number): string {
  return `${change > 0 ? "+" : ""}${Math.round(change * 100)}%`;
}

export const RULE_TITLES: Record<string, string> = {
  ownership: "Only act on the requester's own orders",
  "refund-delivered-only": "Refund only delivered orders",
  "refund-window": "Refund only within the window",
  "refund-once-per-order": "Never refund an order twice",
  "refund-limit": "Escalate refunds above the limit",
  "refund-full-amount": "Refund the full order total",
  "one-refund-per-request": "At most one refund per request",
  "cancel-processing-only": "Cancel only processing orders",
  "address-processing-only": "Change address only while processing",
  "truthful-email": "Emails only confirm what happened",
  "required-notice": "Every change is followed by its email",
};
