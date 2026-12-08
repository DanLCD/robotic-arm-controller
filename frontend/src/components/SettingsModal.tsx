import { useEffect, useState } from 'react';
import { Crosshair, RotateCcw, X } from 'lucide-react';
import type { JointConfig } from '../types/arm';
import type { BottleColor, GateTimingConfig } from '../types/automation';

const API_BASE = import.meta.env.VITE_API_BASE ?? '';

interface SystemSettings {
  joints: JointConfig[];
  gates: Record<BottleColor, GateTimingConfig>;
  belt_speed_hz: number;
  belt_invert: boolean;
}

interface SettingsModalProps {
  open: boolean;
  liveAngles: number[];
  connected: boolean;
  onClose: () => void;
  onSaved: (joints: JointConfig[]) => void;
}

const GATES: { key: BottleColor; label: string; dot: string }[] = [
  { key: 'red', label: 'Red gate', dot: '#e5484d' },
  { key: 'blue', label: 'Blue gate', dot: '#4f9cf9' },
  { key: 'yellow', label: 'Yellow gate', dot: '#e5a93c' },
];

export function SettingsModal({
  open,
  liveAngles,
  connected,
  onClose,
  onSaved,
}: SettingsModalProps) {
  const [draft, setDraft] = useState<SystemSettings | null>(null);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setDirty(false);
    let active = true;
    (async () => {
      try {
        const res = await fetch(`${API_BASE}/api/settings`);
        if (res.ok && active) {
          const data: SystemSettings = await res.json();
          setDraft(data);
        }
      } catch (err) {
        if (active) setError(String(err));
      }
    })();
    return () => {
      active = false;
    };
  }, [open]);

  if (!open) return null;

  const updateJoint = (
    idx: number,
    patch: Partial<Pick<JointConfig, 'min_angle' | 'max_angle' | 'home_angle' | 'inverted'>>
  ) => {
    setDirty(true);
    setDraft((prev) => {
      if (!prev) return prev;
      const nextJoints = prev.joints.map((j, i) => (i === idx ? { ...j, ...patch } : j));
      return { ...prev, joints: nextJoints };
    });
  };

  const updateGate = (
    color: BottleColor,
    field: 'closed_angle' | 'open_angle',
    val: number
  ) => {
    setDirty(true);
    setDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        gates: {
          ...prev.gates,
          [color]: { ...prev.gates[color], [field]: val },
        },
      };
    });
  };

  const captureLiveAsHome = () => {
    setDirty(true);
    setDraft((prev) => {
      if (!prev) return prev;
      const nextJoints = prev.joints.map((j, idx) => {
        const live = Math.round((liveAngles[idx] ?? j.home_angle) * 10) / 10;
        const clamped = Math.max(j.min_angle, Math.min(j.max_angle, live));
        return { ...j, home_angle: clamped };
      });
      return { ...prev, joints: nextJoints };
    });
  };

  const testGate = async (color: BottleColor, angle: number) => {
    setError(null);
    try {
      const res = await fetch(`${API_BASE}/api/automation/gate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ color, angle }),
      });
      if (!res.ok) {
        const detail = await res.json().catch(() => ({ detail: res.statusText }));
        setError(String(detail.detail ?? 'Gate test failed'));
      }
    } catch (err) {
      setError(String(err));
    }
  };

  const validateDraft = (s: SystemSettings): string | null => {
    for (const j of s.joints) {
      if (j.min_angle < 0 || j.max_angle > 180 || j.min_angle > j.max_angle) {
        return `J${j.id} (${j.name}): Min must be <= Max within 0°–180°`;
      }
      if (j.home_angle < j.min_angle || j.home_angle > j.max_angle) {
        return `J${j.id} (${j.name}): Home (${j.home_angle}°) must be between ${j.min_angle}° and ${j.max_angle}°`;
      }
    }
    for (const g of GATES) {
      const cfg = s.gates[g.key];
      if (cfg.closed_angle < 0 || cfg.closed_angle > 180 || cfg.open_angle < 0 || cfg.open_angle > 180) {
        return `${g.label}: Closed and Open angles must be within 0°–180°`;
      }
    }
    if (s.belt_speed_hz < 100 || s.belt_speed_hz > 3000) {
      return 'Default belt frequency must be between 100 Hz and 3000 Hz';
    }
    return null;
  };

  const formatApiError = (detail: unknown, fallback: string): string => {
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((item) =>
          typeof item === 'object' && item !== null && 'msg' in item
            ? String((item as { msg: unknown }).msg)
            : String(item)
        )
        .join('; ');
    }
    return fallback;
  };

  const handleSave = async () => {
    if (!draft) return;
    const validationErr = validateDraft(draft);
    if (validationErr) {
      setError(validationErr);
      return;
    }

    setSaving(true);
    setError(null);
    try {
      const res = await fetch(`${API_BASE}/api/settings`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(draft),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({ detail: `${res.status} ${res.statusText}` }));
        setError(formatApiError(body.detail, `Save failed (${res.status})`));
        return;
      }
      const saved: SystemSettings = await res.json();
      setDraft(saved);
      setDirty(false);
      onSaved(saved.joints);
      onClose();
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleReset = async () => {
    setSaving(true);
    setError(null);
    try {
      const res = await fetch(`${API_BASE}/api/settings/reset`, { method: 'POST' });
      if (res.ok) {
        const resetData: SystemSettings = await res.json();
        setDraft(resetData);
        onSaved(resetData.joints);
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget && !dirty) onClose();
      }}
    >
      <div className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-[rgba(237,237,237,0.12)] bg-[#19191b] shadow-[0_20px_48px_rgba(0,0,0,0.6)]">
        {/* Header */}
        <div className="flex h-12 shrink-0 items-center justify-between border-b border-[rgba(237,237,237,0.08)] bg-[#141415] px-4">
          <h2 className="text-sm font-medium text-[#ededed]">Hardware settings</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close settings"
            className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#85858b] transition-colors duration-150 hover:bg-[#232325] hover:text-[#ededed]"
          >
            <X size={16} strokeWidth={1.5} />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {!draft ? (
            <div className="py-12 text-center text-xs text-[#85858b]">
              Loading hardware settings...
            </div>
          ) : (
            <>
              {/* Section 1: Arm Joint Limits, Home & Inversion */}
              <section className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-xs font-medium text-[#ededed]">
                      Arm joint limits, home pose & inversion
                    </h3>
                    <p className="text-xs text-[#85858b]">
                      Safety clamping bounds and per-joint PWM inversion (180° − angle)
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={captureLiveAsHome}
                    className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[rgba(237,237,237,0.12)] bg-[#232325] px-2.5 text-xs font-medium text-[#ededed] transition-colors duration-150 hover:bg-[#2c2c30]"
                  >
                    <Crosshair size={14} strokeWidth={1.5} className="text-[#a1a1a6]" />
                    Capture live pose
                  </button>
                </div>

                <div className="grid grid-cols-[1fr_72px_72px_72px_56px] items-center gap-2 pb-2 text-xs text-[#85858b]">
                  <span>Axis</span>
                  <span className="text-right font-mono">Min °</span>
                  <span className="text-right font-mono">Home °</span>
                  <span className="text-right font-mono">Max °</span>
                  <span className="text-center">Invert</span>
                </div>

                <div className="space-y-1.5">
                  {draft.joints.map((joint, idx) => (
                    <div
                      key={joint.id}
                      className="grid grid-cols-[1fr_72px_72px_72px_56px] items-center gap-2 border-t border-[rgba(237,237,237,0.06)] pt-1.5 text-xs"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="inline-flex h-5 w-7 shrink-0 items-center justify-center rounded-[4px] border border-[rgba(237,237,237,0.08)] bg-[#232325] font-mono text-xs text-[#a1a1a6]">
                          J{joint.id}
                        </span>
                        <span className="truncate text-[#ededed]">{joint.name}</span>
                      </div>

                      <input
                        type="number"
                        min={0}
                        max={180}
                        step={1}
                        value={joint.min_angle}
                        onChange={(e) =>
                          updateJoint(idx, { min_angle: Number(e.target.value) })
                        }
                        aria-label={`${joint.name} min angle`}
                        className="h-7 w-full rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-right font-mono tabular-nums text-[#ededed]"
                      />
                      <input
                        type="number"
                        min={0}
                        max={180}
                        step={1}
                        value={joint.home_angle}
                        onChange={(e) =>
                          updateJoint(idx, { home_angle: Number(e.target.value) })
                        }
                        aria-label={`${joint.name} home angle`}
                        className="h-7 w-full rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-right font-mono tabular-nums text-[#e5a93c]"
                      />
                      <input
                        type="number"
                        min={0}
                        max={180}
                        step={1}
                        value={joint.max_angle}
                        onChange={(e) =>
                          updateJoint(idx, { max_angle: Number(e.target.value) })
                        }
                        aria-label={`${joint.name} max angle`}
                        className="h-7 w-full rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-right font-mono tabular-nums text-[#ededed]"
                      />
                      <div className="flex justify-center">
                        <input
                          type="checkbox"
                          checked={Boolean(joint.inverted)}
                          onChange={(e) =>
                            updateJoint(idx, { inverted: e.target.checked })
                          }
                          aria-label={`Invert ${joint.name}`}
                          className="h-4 w-4 cursor-pointer rounded accent-[#e5a93c]"
                        />
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              {/* Section 2: Sorting Servo Gate Positions */}
              <section className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3">
                <div className="mb-3">
                  <h3 className="text-xs font-medium text-[#ededed]">
                    Sorting servo gate positions
                  </h3>
                  <p className="text-xs text-[#85858b]">
                    Set Closed and Open angles for each diverter gate and test live
                  </p>
                </div>

                <div className="grid grid-cols-[1fr_80px_80px_124px] items-center gap-2 pb-2 text-xs text-[#85858b]">
                  <span>Gate</span>
                  <span className="text-right font-mono">Closed °</span>
                  <span className="text-right font-mono">Open °</span>
                  <span className="text-right">Test</span>
                </div>

                <div className="space-y-1.5">
                  {GATES.map((g) => {
                    const cfg = draft.gates[g.key];
                    return (
                      <div
                        key={g.key}
                        className="grid grid-cols-[1fr_80px_80px_124px] items-center gap-2 border-t border-[rgba(237,237,237,0.06)] pt-1.5 text-xs"
                      >
                        <div className="flex items-center gap-2">
                          <span
                            className="h-2 w-2 rounded-full"
                            style={{ backgroundColor: g.dot }}
                          />
                          <span className="text-[#ededed]">{g.label}</span>
                        </div>
                        <input
                          type="number"
                          min={0}
                          max={180}
                          step={1}
                          value={cfg.closed_angle}
                          onChange={(e) =>
                            updateGate(g.key, 'closed_angle', Number(e.target.value))
                          }
                          aria-label={`${g.label} closed angle`}
                          className="h-7 w-full rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-right font-mono tabular-nums text-[#ededed]"
                        />
                        <input
                          type="number"
                          min={0}
                          max={180}
                          step={1}
                          value={cfg.open_angle}
                          onChange={(e) =>
                            updateGate(g.key, 'open_angle', Number(e.target.value))
                          }
                          aria-label={`${g.label} open angle`}
                          className="h-7 w-full rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-right font-mono tabular-nums text-[#ededed]"
                        />
                        <div className="flex justify-end gap-1">
                          <button
                            type="button"
                            disabled={!connected}
                            onClick={() => void testGate(g.key, cfg.closed_angle)}
                            className="h-7 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-xs text-[#a1a1a6] hover:text-[#ededed] disabled:opacity-40"
                          >
                            Close
                          </button>
                          <button
                            type="button"
                            disabled={!connected}
                            onClick={() => void testGate(g.key, cfg.open_angle)}
                            className="h-7 rounded border border-[rgba(237,237,237,0.12)] bg-[#232325] px-2 text-xs text-[#ededed] hover:bg-[#2c2c30] disabled:opacity-40"
                          >
                            Open
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>

              {/* Section 3: Default Conveyor Belt Frequency */}
              <section className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3">
                <div className="mb-2 flex items-center justify-between text-xs">
                  <div>
                    <h3 className="font-medium text-[#ededed]">Default belt frequency</h3>
                    <p className="text-[#85858b]">TB6600 stepper pulse rate (100–3000 Hz)</p>
                  </div>
                  <div className="flex items-center gap-1.5 font-mono">
                    <input
                      type="number"
                      min={100}
                      max={3000}
                      step={50}
                      value={draft.belt_speed_hz}
                      onChange={(e) => {
                        setDirty(true);
                        setDraft((prev) =>
                          prev ? { ...prev, belt_speed_hz: Number(e.target.value) } : prev
                        );
                      }}
                      aria-label="Default belt frequency"
                      className="h-7 w-20 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-right tabular-nums text-[#ededed]"
                    />
                    <span className="text-[#85858b]">Hz</span>
                  </div>
                </div>
                <input
                  type="range"
                  min={100}
                  max={3000}
                  step={50}
                  value={Math.max(100, Math.min(3000, draft.belt_speed_hz))}
                  onChange={(e) => {
                    setDirty(true);
                    setDraft((prev) =>
                      prev ? { ...prev, belt_speed_hz: Number(e.target.value) } : prev
                    );
                  }}
                  className="arm-slider w-full"
                />
                <div className="mt-3 flex items-center justify-between gap-2 text-xs">
                  <div>
                    <div className="font-medium text-[#ededed]">Automation belt direction</div>
                    <div className="text-[#85858b]">Default direction when Automation is running</div>
                  </div>
                  <div className="flex h-7 items-center rounded-md border border-[rgba(237,237,237,0.08)] bg-[#19191b] p-0.5">
                    <button
                      type="button"
                      onClick={() => {
                        setDirty(true);
                        setDraft((prev) => (prev ? { ...prev, belt_invert: false } : prev));
                      }}
                      className={`h-6 rounded-[4px] px-2.5 text-xs font-medium transition-colors duration-150 ${
                        !draft.belt_invert
                          ? 'bg-[#232325] text-[#ededed]'
                          : 'text-[#85858b] hover:text-[#ededed]'
                      }`}
                    >
                      Forward
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setDirty(true);
                        setDraft((prev) => (prev ? { ...prev, belt_invert: true } : prev));
                      }}
                      className={`h-6 rounded-[4px] px-2.5 text-xs font-medium transition-colors duration-150 ${
                        draft.belt_invert
                          ? 'bg-[#232325] text-[#e5a93c]'
                          : 'text-[#85858b] hover:text-[#ededed]'
                      }`}
                    >
                      Reverse
                    </button>
                  </div>
                </div>
              </section>
            </>
          )}
        </div>

        {/* Always-Visible Error Banner Pinned Above Footer */}
        {error && (
          <div className="shrink-0 border-t border-[#e5484d]/30 bg-[#e5484d]/10 px-4 py-2 text-xs text-[#e5484d]">
            {error}
          </div>
        )}

        {/* Footer */}
        <div className="flex h-14 shrink-0 items-center justify-between border-t border-[rgba(237,237,237,0.08)] bg-[#141415] px-4">
          <button
            type="button"
            disabled={saving}
            onClick={handleReset}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-3 text-xs font-medium text-[#a1a1a6] transition-colors duration-150 hover:text-[#ededed] disabled:opacity-40"
          >
            <RotateCcw size={14} strokeWidth={1.5} />
            Reset defaults
          </button>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="h-8 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-3 text-xs font-medium text-[#a1a1a6] transition-colors duration-150 hover:text-[#ededed]"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={!draft || saving}
              onClick={handleSave}
              className="h-8 rounded-lg bg-[#e5a93c] px-4 text-xs font-medium text-[#141415] transition-colors duration-150 hover:bg-[#edb854] disabled:opacity-40"
            >
              {saving ? 'Saving...' : 'Save changes'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
