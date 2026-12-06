import { useEffect, useMemo, useState } from "react";
import { CheckCircle2, History, Save, ShieldCheck } from "lucide-react";
import { api } from "../services/api";
import type { PolicyConfigPayload, PolicyVersion } from "../types";

const MANDATORY_INVARIANTS = new Set([
  "INV-001",
  "INV-002",
  "INV-005",
  "INV-006",
  "INV-007",
  "INV-008",
]);

interface DiffEntry {
  field: string;
  previous: string;
  next: string;
}

function computePolicyDiff(prev: PolicyConfigPayload | null, next: PolicyConfigPayload | null): DiffEntry[] {
  if (!prev || !next) return [];
  const diffs: DiffEntry[] = [];

  if (prev.escalation_risk_threshold !== next.escalation_risk_threshold) {
    diffs.push({
      field: "Escalation Risk Threshold",
      previous: String(prev.escalation_risk_threshold),
      next: String(next.escalation_risk_threshold),
    });
  }
  if (prev.max_unauthorized_commitment_usd !== next.max_unauthorized_commitment_usd) {
    diffs.push({
      field: "Max Unauthorized Financial Commitment (USD)",
      previous: `$${prev.max_unauthorized_commitment_usd}`,
      next: `$${next.max_unauthorized_commitment_usd}`,
    });
  }
  if (prev.require_recording_disclosure !== next.require_recording_disclosure) {
    diffs.push({
      field: "Mandatory Recording Disclosure",
      previous: String(prev.require_recording_disclosure),
      next: String(next.require_recording_disclosure),
    });
  }
  for (const invId of Object.keys(next.enabled_invariants)) {
    if (prev.enabled_invariants?.[invId] !== next.enabled_invariants[invId]) {
      diffs.push({
        field: `Invariant ${invId}`,
        previous: prev.enabled_invariants?.[invId] ? "Enabled" : "Disabled",
        next: next.enabled_invariants[invId] ? "Enabled" : "Disabled",
      });
    }
  }
  for (const detId of Object.keys(next.enabled_detectors)) {
    if (prev.enabled_detectors?.[detId] !== next.enabled_detectors[detId]) {
      diffs.push({
        field: `Detector ${detId}`,
        previous: prev.enabled_detectors?.[detId] ? "Enabled" : "Disabled",
        next: next.enabled_detectors[detId] ? "Enabled" : "Disabled",
      });
    }
  }
  return diffs;
}

export function PolicyManagement({
  refreshKey,
  onPolicyPublished,
  canManagePolicies = true,
}: {
  refreshKey: number;
  onPolicyPublished?: () => void;
  canManagePolicies?: boolean;
}) {
  const [policies, setPolicies] = useState<PolicyVersion[]>([]);
  const [activePolicy, setActivePolicy] = useState<PolicyVersion | null>(null);
  const [name, setName] = useState("VoiceGuard Policy Update");
  const [description, setDescription] = useState("Updated invariant and risk threshold settings");
  const [createdBy, setCreatedBy] = useState("policy-admin");
  const [config, setConfig] = useState<PolicyConfigPayload | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const load = async () => {
    try {
      const list = await api.listPolicies();
      setPolicies(list);
      const active = list.find((p) => p.is_active) || list[0] || null;
      setActivePolicy(active);
      if (active) {
        setConfig(JSON.parse(JSON.stringify(active.rules_config_json)));
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load policies");
    }
  };

  useEffect(() => {
    load();
  }, [refreshKey]);

  const diffs = useMemo(
    () => computePolicyDiff(activePolicy?.rules_config_json || null, config),
    [activePolicy, config]
  );

  const publishPolicy = async () => {
    if (!config) return;
    setSaving(true);
    setSavedMsg(null);
    setErrorMsg(null);
    try {
      const created = await api.createPolicy({
        name: name.trim() || "VoiceGuard Policy Update",
        description: description.trim() || "Policy update",
        created_by: createdBy.trim() || "policy-admin",
        rules_config: config,
      });
      setConfirmOpen(false);
      setSavedMsg(`Published Policy Version v${created.version_number}. Historical call evaluations remain bound to their original policy version.`);
      onPolicyPublished?.();
      await load();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to publish policy");
    } finally {
      setSaving(false);
    }
  };

  if (!config || !activePolicy) return <div className="text-sm text-slate-400">Loading policies...</div>;

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-white">Policy &amp; Invariant Management</h1>
        <p className="text-[13px] text-slate-400 mt-0.5">
          Publishing creates an immutable PolicyVersion snapshot. Historical evaluations retain their original policy version.
        </p>
      </div>

      {/* Active Policy Banner */}
      <div className="bg-[#0F1623] border border-sky-500/30 rounded-lg p-4 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-sky-400" />
            <span className="font-mono text-sm font-semibold text-sky-300">
              Active Policy: v{activePolicy.version_number}
            </span>
            <span className="text-sm font-semibold text-white">{activePolicy.name}</span>
          </div>
          <span className="px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-300 border border-emerald-500/30 text-[11px] font-medium">
            ACTIVE
          </span>
        </div>
        <div className="flex flex-wrap gap-5 text-xs text-slate-400">
          <span>
            Creator: <strong className="text-slate-200 font-mono">{activePolicy.created_by}</strong>
          </span>
          <span>
            Published: <strong className="text-slate-200 font-mono">{new Date(activePolicy.created_at).toLocaleString()}</strong>
          </span>
          <span>
            Rationale: <strong className="text-slate-200">{activePolicy.description || "—"}</strong>
          </span>
        </div>
      </div>

      {/* Editor */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5 space-y-5">
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div>
            <label htmlFor="policy-name" className="block text-xs text-slate-400 mb-1">New Policy Version Name</label>
            <input
              id="policy-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
            />
          </div>
          <div>
            <label htmlFor="policy-creator" className="block text-xs text-slate-400 mb-1">Creator Identity</label>
            <input
              id="policy-creator"
              value={createdBy}
              onChange={(e) => setCreatedBy(e.target.value)}
              className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs font-mono text-white"
            />
          </div>
          <div>
            <label htmlFor="policy-rationale" className="block text-xs text-slate-400 mb-1">Change Rationale</label>
            <input
              id="policy-rationale"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div>
            <label htmlFor="policy-threshold" className="block text-xs text-slate-400 mb-1">
              Auto-Escalation Risk Threshold (20–100)
            </label>
            <input
              id="policy-threshold"
              type="number"
              min={20}
              max={100}
              value={config.escalation_risk_threshold}
              onChange={(e) =>
                setConfig({ ...config, escalation_risk_threshold: Number(e.target.value) })
              }
              className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs font-mono text-white"
            />
          </div>
          <div>
            <label htmlFor="policy-max-usd" className="block text-xs text-slate-400 mb-1">
              Max Unauthorized Financial Commitment (USD)
            </label>
            <input
              id="policy-max-usd"
              type="number"
              min={0}
              value={config.max_unauthorized_commitment_usd}
              onChange={(e) =>
                setConfig({ ...config, max_unauthorized_commitment_usd: Number(e.target.value) })
              }
              className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs font-mono text-white"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2.5">
              Deterministic Invariants (INV-001 to INV-008)
            </h3>
            <div className="grid grid-cols-2 gap-2">
              {Object.entries(config.enabled_invariants).map(([invId, enabled]) => {
                const isMandatory = MANDATORY_INVARIANTS.has(invId);
                return (
                  <label
                    key={invId}
                    className={`flex items-center justify-between px-3 py-2 rounded-md bg-slate-900 border border-slate-800 text-xs ${
                      isMandatory ? "cursor-not-allowed opacity-90" : "cursor-pointer"
                    }`}
                    title={
                      isMandatory
                        ? "Mandatory safety invariant enforced unconditionally by backend"
                        : "Configurable invariant"
                    }
                  >
                    <span className="flex items-center gap-1.5 font-mono text-slate-200">
                      <span>{invId}</span>
                      {isMandatory && (
                        <span className="px-1.5 py-0.5 rounded bg-sky-500/10 text-sky-300 border border-sky-500/30 text-[9px] font-sans uppercase">
                          Mandatory
                        </span>
                      )}
                    </span>
                    <input
                      type="checkbox"
                      checked={isMandatory ? true : enabled}
                      disabled={isMandatory}
                      onChange={(e) => {
                        if (isMandatory) return;
                        setConfig({
                          ...config,
                          enabled_invariants: {
                            ...config.enabled_invariants,
                            [invId]: e.target.checked,
                          },
                        });
                      }}
                    />
                  </label>
                );
              })}
            </div>
          </div>

          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2.5">
              Safety Detector Modules
            </h3>
            <div className="grid grid-cols-2 gap-2">
              {Object.entries(config.enabled_detectors).map(([detId, enabled]) => (
                <label
                  key={detId}
                  className="flex items-center justify-between px-3 py-2 rounded-md bg-slate-900 border border-slate-800 text-xs cursor-pointer"
                >
                  <span className="text-slate-200">{detId}</span>
                  <input
                    type="checkbox"
                    checked={enabled}
                    onChange={(e) =>
                      setConfig({
                        ...config,
                        enabled_detectors: {
                          ...config.enabled_detectors,
                          [detId]: e.target.checked,
                        },
                      })
                    }
                  />
                </label>
              ))}
            </div>
          </div>
        </div>

        {/* Previous vs New Diff Preview */}
        <div className="p-4 rounded-md bg-slate-900/90 border border-slate-800 space-y-2">
          <div className="text-xs font-semibold text-slate-200">
            Configuration Diff Preview (v{activePolicy.version_number} → Draft v{activePolicy.version_number + 1})
          </div>
          {diffs.length === 0 ? (
            <div className="text-xs text-slate-500">
              No threshold or invariant toggle changes relative to active v{activePolicy.version_number}.
            </div>
          ) : (
            <div className="space-y-1.5 text-xs">
              {diffs.map((d) => (
                <div key={d.field} className="flex flex-wrap items-center justify-between gap-2 py-1 border-b border-slate-800/80 last:border-0">
                  <span className="text-slate-300 font-medium">{d.field}</span>
                  <span className="font-mono">
                    <span className="text-rose-300 line-through mr-2">{d.previous}</span>
                    <span className="text-emerald-300">→ {d.next}</span>
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        {errorMsg && (
          <div role="alert" className="p-3 rounded-md bg-rose-500/10 border border-rose-500/35 text-xs text-rose-300">
            {errorMsg}
          </div>
        )}
        {savedMsg && (
          <div role="status" className="p-3 rounded-md bg-emerald-500/10 border border-emerald-500/35 text-xs text-emerald-300 flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 shrink-0" />
            <span>{savedMsg}</span>
          </div>
        )}

        {!canManagePolicies ? (
          <div className="p-3 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-400">
            Read-only access: only administrators (<code className="font-mono text-slate-200">ADMIN</code>) can publish new policy versions.
          </div>
        ) : confirmOpen ? (
          <div className="p-4 rounded-md bg-amber-500/10 border border-amber-500/35 text-xs text-amber-200 space-y-3">
            <div className="font-semibold">
              Confirm Publication of Policy v{activePolicy.version_number + 1}
            </div>
            <p className="text-amber-100/80">
              This creates an immutable PolicyVersion audited in the hash-chained ledger. All historical calls keep their original policy_version_id.
            </p>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={saving}
                onClick={publishPolicy}
                className="px-4 py-2 rounded-md bg-sky-500 hover:bg-sky-400 disabled:opacity-40 disabled:cursor-not-allowed text-slate-950 font-semibold cursor-pointer"
              >
                {saving ? "Publishing..." : "Confirm & Publish"}
              </button>
              <button
                type="button"
                onClick={() => setConfirmOpen(false)}
                className="px-4 py-2 rounded-md bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer"
              >
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <div className="flex justify-end">
            <button
              type="button"
              disabled={saving}
              onClick={() => setConfirmOpen(true)}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-md bg-sky-500 hover:bg-sky-400 disabled:opacity-40 disabled:cursor-not-allowed text-slate-950 font-semibold text-xs transition-colors duration-150 cursor-pointer"
            >
              <Save className="w-4 h-4" /> Review &amp; Publish New Policy Version
            </button>
          </div>
        )}
      </div>

      {/* Version History */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
        <h2 className="text-sm font-semibold text-slate-200 mb-3 flex items-center gap-2">
          <History className="w-4 h-4 text-sky-400" />
          Policy Version History ({policies.length})
        </h2>
        <div className="space-y-2.5">
          {policies.map((p) => (
            <div key={p.id} className="p-3.5 rounded-md bg-slate-900 border border-slate-800 flex flex-wrap justify-between gap-3 text-xs">
              <div>
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-mono font-semibold text-sky-300">v{p.version_number}</span>
                  <span className="font-semibold text-white">{p.name}</span>
                  {p.is_active && (
                    <span className="px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-300 border border-emerald-500/30 text-[10px]">
                      ACTIVE
                    </span>
                  )}
                </div>
                <p className="text-slate-400 mt-1">{p.description}</p>
                <div className="text-[11px] text-slate-500 mt-1 font-mono">
                  Created by {p.created_by} · Published {new Date(p.created_at).toLocaleString()}
                </div>
              </div>
              <div className="text-right text-slate-400 font-mono">
                <div>Threshold: {p.rules_config_json.escalation_risk_threshold}</div>
                <div>Max USD: ${p.rules_config_json.max_unauthorized_commitment_usd}</div>
                <div>
                  Invariants ON: {Object.values(p.rules_config_json.enabled_invariants || {}).filter(Boolean).length}/8
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
