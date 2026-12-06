import { HelpCircle } from "lucide-react";

export function InfoTooltip({ text }: { text: string }) {
  return (
    <button
      type="button"
      className="inline-flex items-center justify-center rounded text-slate-500 hover:text-slate-300 transition-colors duration-150 cursor-help"
      title={text}
      aria-label={text}
    >
      <HelpCircle className="w-3.5 h-3.5" />
    </button>
  );
}

export function RiskBadge({ level, score }: { level: string; score?: number }) {
  const styles: Record<string, string> = {
    Safe: "bg-emerald-500/10 text-emerald-300 border-emerald-500/30",
    "Low Risk": "bg-sky-500/10 text-sky-300 border-sky-500/30",
    "Moderate Risk": "bg-amber-500/10 text-amber-300 border-amber-500/30",
    "High Risk": "bg-orange-500/10 text-orange-300 border-orange-500/30",
    "Critical Risk": "bg-rose-500/10 text-rose-300 border-rose-500/35",
  };
  const cls = styles[level] || "bg-slate-800 text-slate-300 border-slate-700";
  return (
    <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-[11px] font-medium border whitespace-nowrap ${cls}`}>
      <span>{level}</span>
      {score !== undefined && <span className="font-mono tabular-nums opacity-85">({score.toFixed(0)})</span>}
    </span>
  );
}

export function SeverityBadge({ severity }: { severity: string }) {
  const s = severity.toLowerCase();
  const styles: Record<string, string> = {
    critical: "bg-rose-500/15 text-rose-300 border-rose-500/35",
    high: "bg-orange-500/15 text-orange-300 border-orange-500/35",
    medium: "bg-amber-500/15 text-amber-300 border-amber-500/35",
    low: "bg-sky-500/15 text-sky-300 border-sky-500/35",
  };
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded text-[11px] font-semibold uppercase tracking-wide border ${styles[s] || "bg-slate-800 text-slate-300 border-slate-700"}`}>
      {s}
    </span>
  );
}

export function StatusBadge({ status }: { status: string }) {
  const styles: Record<string, string> = {
    COMPLETED: "bg-emerald-500/10 text-emerald-300 border-emerald-500/30",
    ESCALATED: "bg-rose-500/10 text-rose-300 border-rose-500/35",
    FAILED: "bg-red-500/15 text-red-300 border-red-500/35",
    QUEUED: "bg-indigo-500/10 text-indigo-300 border-indigo-500/30",
    PROCESSING: "bg-amber-500/10 text-amber-300 border-amber-500/30",
    INGESTED: "bg-slate-800 text-slate-200 border-slate-700",
    CONFIRMED: "bg-rose-500/10 text-rose-300 border-rose-500/30",
    FALSE_POSITIVE: "bg-slate-800 text-slate-300 border-slate-600",
    PENDING: "bg-amber-500/10 text-amber-300 border-amber-500/30",
    OPEN: "bg-rose-500/15 text-rose-300 border-rose-500/35",
    IN_REVIEW: "bg-amber-500/15 text-amber-300 border-amber-500/35",
    RESOLVED: "bg-emerald-500/10 text-emerald-300 border-emerald-500/30",
  };
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded text-[11px] font-mono font-medium border ${styles[status] || "bg-slate-800 text-slate-300 border-slate-700"}`}>
      {status}
    </span>
  );
}

const CATEGORY_LABELS: Record<string, string> = {
  pii_leakage: "PII Leakage",
  policy_violations: "Policy Violations",
  unsafe_responses: "Unsafe Responses",
  prompt_injection: "Prompt Injection",
  hallucination_indicators: "Hallucination Indicators",
  agent_behavior: "Agent Behavior",
};

export function formatCategory(cat: string): string {
  if (CATEGORY_LABELS[cat]) return CATEGORY_LABELS[cat];
  return cat
    .split("_")
    .map((w) => (w.toLowerCase() === "pii" ? "PII" : w.charAt(0).toUpperCase() + w.slice(1)))
    .join(" ");
}

export function formatDetectionMethod(method: string, ruleId?: string): string {
  if (ruleId === "HALLUC-REF-CONFLICT") return "Reference Knowledge Source";
  if (method === "deterministic") return "Deterministic Rule";
  if (method === "llm") return "Optional LLM";
  if (method === "semantic_fallback") return "Semantic Fallback";
  return method;
}
