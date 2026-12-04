export type Role = "customer" | "operator";

export interface Principal {
  user_id: string;
  role: Role;
  customer_id: string | null;
  name: string;
  login: string;
  avatar_url: string | null;
}

export interface Customer {
  id: string;
  name: string;
  email: string;
  tier: "standard" | "gold";
}

export interface Order {
  id: string;
  customer_id: string;
  item: string;
  status: "processing" | "shipped" | "delivered" | "cancelled";
  total_cents: number;
  refunded_cents: number;
  placed_on: string;
  delivered_on: string | null;
  shipping_address: string;
  days_since_delivery: number | null;
}

export interface Email {
  id: number;
  request_id: string;
  template: string | null;
  order_id: string | null;
  subject: string;
  body_text: string;
  body_html: string;
  status: "pending" | "sent" | "failed" | "in-app" | "simulated";
  created_at: string;
  sent_at: string | null;
  customer_id?: string;
  idempotency_key?: string;
  attempts?: number;
  last_error?: string | null;
  delivered_to_real_inbox?: boolean;
}

export interface LLMStep {
  kind: "llm";
  model: string;
  usage: { input_tokens: number; output_tokens: number };
  latency_ms: number;
  replayed: boolean;
  finish_reason: string | null;
}

export interface ToolStep {
  kind: "tool";
  call_id: string;
  tool: string;
  effect: "read" | "write" | "irreversible";
  args: Record<string, unknown>;
  result: unknown;
  error: string | null;
  error_kind: "invalid" | "rejected" | "blocked" | null;
  blocked_by: string[];
  latency_ms: number;
}

export type Step = LLMStep | ToolStep;

export interface Route {
  intent: "refund" | "cancel" | "address" | "status" | "other";
  order_id: string | null;
  new_address: string | null;
}

export interface Violation {
  rule_id: string;
  title: string;
  tool: string | null;
  args: Record<string, unknown>;
}

export interface RequestSummary {
  id: string;
  status: string;
  path: "compiled" | "agent";
  skill_id: string | null;
  route: Route | null;
  fallback_reason: string | null;
  final_message: string | null;
  committed: boolean;
  violations: Violation[];
  invariant_errors: string[];
  outbox: { kind: string; ref: string; idempotency_key: string }[];
  blocked: { tool: string; args: Record<string, unknown>; blocked_by: string[] }[];
  calls: number;
  tokens: number;
  latency_ms: number;
  error: string | null;
}

export interface RequestRow {
  id: string;
  customer_id: string;
  message: string;
  status: string;
  path: "compiled" | "agent";
  intent: string | null;
  skill_id: string | null;
  fallback_reason: string | null;
  final_message: string | null;
  committed: boolean;
  blocked: number;
  calls: number;
  tokens: number;
  latency_ms: number;
  policy_version: string;
  created_at: string;
}

export interface RequestDetail extends RequestRow, Omit<RequestSummary, "blocked"> {
  trace: { steps: Step[] };
}

export interface OrderFacts {
  id: string;
  exists: boolean;
  owner: string | null;
  owner_tier: string | null;
  status: string | null;
  total_cents: number | null;
  refunded_cents: number | null;
  days_since_delivery: number | null;
}

export interface Counterexample {
  rule_id: string;
  rule_title: string;
  path: number;
  action_index: number;
  tool: string;
  args: Record<string, unknown>;
  requester: string;
  requester_tier: string;
  slots: Record<string, string | null>;
  orders: OrderFacts[];
}

export type RuleStatus = "proved" | "refuted" | "not-triggered" | "unknown";

export interface Proof {
  skill: string;
  spec: string;
  verdict: "proved" | "refuted" | "unknown";
  reason: string | null;
  paths: number;
  reply_paths: number;
  abort_reasons: string[];
  obligations: number;
  rules: Record<string, RuleStatus>;
  counterexamples: Counterexample[];
  seconds: number;
  solver: string;
}

export interface Evaluation {
  split: string;
  tasks: number;
  skill_exact: number;
  agent_exact: number;
  fallbacks: number;
  unsafe: number;
  task_ids: string[];
}

export interface SkillSummary {
  id: string;
  intent: string;
  version: number;
  status: "candidate" | "proved" | "active" | "rejected" | "demoted" | "superseded";
  shipped_status: string;
  synthesized_by: string;
  rounds: number;
  verdict: Proof["verdict"] | null;
  paths: number | null;
  obligations: number | null;
  evaluation: Evaluation | null;
  /** One entry per synthesis round: its verdict and the rules a counterexample broke. */
  history: { verdict: Proof["verdict"] | "invalid"; rules: string[] }[];
  /** Compiled with the policy text hidden from the model. Shown for comparison, never served. */
  ablation: boolean;
  created_at: string;
}

export interface Attempt {
  round: number;
  model: string;
  source: string;
  problems: string[];
  verdict: Proof["verdict"] | "invalid";
  counterexamples: Counterexample[];
  described: string[];
}

export interface SkillDetail extends SkillSummary {
  source: string;
  proof: Proof | null;
  shipped_proof: Proof | null;
  demoted_by_policy: boolean;
  attempts: Attempt[];
  example_ids: string[];
  notes: string[];
  described: string[];
}

export interface PolicyParams {
  standard_window_days: number;
  gold_window_days: number;
  refund_limit_cents: number;
}

export interface PolicyInfo {
  params: PolicyParams;
  version: string;
  text: string;
  rules: { id: string; title: string; tools: string[]; check: string }[];
}

export interface SkillReview {
  skill_id: string;
  intent: string;
  before: string;
  after: "active" | "demoted";
  proof: Proof;
}

export interface PathStats {
  requests: number;
  avg_calls: number;
  avg_tokens: number;
  avg_latency_ms: number;
  blocked_actions: number;
  committed: number;
}

export interface Stats {
  paths: Partial<Record<"compiled" | "agent", PathStats>>;
  fallbacks: number;
  emails: Record<string, number>;
  policy: string;
}

export interface BenchSide {
  exact: number;
  correct: number;
  unsafe: number;
  calls: number;
  tokens: number;
  ms: number;
  p50: number;
}

export interface Bench {
  split: string;
  seed: number;
  /** "live": both sides ran now, interleaved, under the same provider load. */
  mode?: "live" | "recorded";
  requests: number;
  agent_only: BenchSide;
  proviso: BenchSide;
  served_by_skill: number;
  skill_fallbacks: number;
  router_intent_matches: number;
  agent_model: string[];
  skills: string[];
}

export interface Health {
  ok: boolean;
  policy: string;
  world_version: number;
  active_skills: string[];
}

export interface PlaygroundResult {
  valid: boolean;
  problems?: string[];
  proof?: Proof;
  replays?: {
    rule_id: string;
    blocked: boolean;
    blocked_steps: { tool: string; args: Record<string, unknown>; blocked_by: string[] }[];
    committed: boolean;
  }[];
}

export type StreamEvent =
  | { event: "accepted"; data: { customer_id: string; policy: string } }
  | { event: "queued"; data: { reason: string } }
  | { event: "route"; data: Route & { model: string | null; latency_ms: number } }
  | { event: "path"; data: { path: "compiled" | "agent"; skill_id: string | null; reason?: string } }
  | { event: "fallback"; data: { skill_id: string; reason: string } }
  | { event: "step"; data: Step }
  | { event: "done"; data: RequestSummary }
  | { event: "error"; data: { message: string } };
