import { useEffect, useRef, useState } from 'react';
import { Crosshair, FlipHorizontal2, FlipVertical2, RotateCcw, X } from 'lucide-react';
import type { JointConfig } from '../types/arm';
import type { BottleColor, GateTimingConfig } from '../types/automation';
import { ArmSlider } from './ArmSlider';
import { MjpegImage } from './MjpegImage';

const API_BASE = import.meta.env.VITE_API_BASE ?? '';

interface SystemSettings {
  joints: JointConfig[];
  gates: Record<BottleColor, GateTimingConfig>;
  belt_speed_hz: number;
  belt_invert: boolean;
  camera_roi: number[];
  camera_flip_h: boolean;
  camera_flip_v: boolean;
}

interface SettingsModalProps {
  open: boolean;
  liveAngles: number[];
  connected: boolean;
  cameraAvailable?: boolean;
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
  cameraAvailable = false,
  onClose,
  onSaved,
}: SettingsModalProps) {
  const [draft, setDraft] = useState<SystemSettings | null>(null);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedFlip, setSavedFlip] = useState<{ h: boolean; v: boolean }>({ h: false, v: false });

  const roiBoxRef = useRef<HTMLDivElement | null>(null);
  const roiDragRef = useRef<{
    mode: 'move' | 'nw' | 'ne' | 'sw' | 'se';
    startX: number;
    startY: number;
    orig: [number, number, number, number];
  } | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setDirty(false);
    let active = true;
    (async () => {
      try {
        const res = await fetch(`${API_BASE}/api/settings`);
        if (!active) return;
        if (!res.ok) {
          const body = await res.json().catch(() => ({ detail: res.statusText }));
          setError(String(body.detail ?? `Failed to load settings (${res.status})`));
          return;
        }
        const data: SystemSettings = await res.json();
        if (active) {
          setDraft({
            ...data,
            belt_invert: Boolean(data.belt_invert),
            camera_roi:
              Array.isArray(data.camera_roi) && data.camera_roi.length === 4
                ? data.camera_roi
                : [0.25, 0.2, 0.75, 0.8],
            camera_flip_h: Boolean(data.camera_flip_h),
            camera_flip_v: Boolean(data.camera_flip_v),
          });
          setSavedFlip({
            h: Boolean(data.camera_flip_h),
            v: Boolean(data.camera_flip_v),
          });
        }
      } catch (err) {
        if (active) setError(String(err));
      }
    })();
    return () => {
      active = false;
    };
  }, [open]);

  // Close on Escape
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  // Interactive pointer drag/resize for the camera ROI bounding box
  useEffect(() => {
    if (!open) {
      roiDragRef.current = null;
      return;
    }
    const onPointerMove = (e: PointerEvent) => {
      const drag = roiDragRef.current;
      const box = roiBoxRef.current;
      if (!drag || !box) return;
      const rect = box.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;

      const dx = (e.clientX - drag.startX) / rect.width;
      const dy = (e.clientY - drag.startY) / rect.height;
      let [x1, y1, x2, y2] = drag.orig;
      const minSize = 0.08;

      if (drag.mode === 'move') {
        const w = x2 - x1;
        const h = y2 - y1;
        x1 = Math.max(0, Math.min(1 - w, x1 + dx));
        y1 = Math.max(0, Math.min(1 - h, y1 + dy));
        x2 = x1 + w;
        y2 = y1 + h;
      } else {
        if (drag.mode.includes('w')) x1 = Math.max(0, Math.min(x2 - minSize, x1 + dx));
        if (drag.mode.includes('e')) x2 = Math.min(1, Math.max(x1 + minSize, x2 + dx));
        if (drag.mode.includes('n')) y1 = Math.max(0, Math.min(y2 - minSize, y1 + dy));
        if (drag.mode.includes('s')) y2 = Math.min(1, Math.max(y1 + minSize, y2 + dy));
      }

      const rounded: [number, number, number, number] = [
        Math.round(x1 * 1000) / 1000,
        Math.round(y1 * 1000) / 1000,
        Math.round(x2 * 1000) / 1000,
        Math.round(y2 * 1000) / 1000,
      ];
      setDirty(true);
      setDraft((prev) => (prev ? { ...prev, camera_roi: rounded } : prev));
    };

    const onPointerEnd = () => {
      roiDragRef.current = null;
    };

    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerEnd);
    window.addEventListener('pointercancel', onPointerEnd);
    return () => {
      roiDragRef.current = null;
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', onPointerEnd);
      window.removeEventListener('pointercancel', onPointerEnd);
    };
  }, [open]);

  if (!open) return null;

  const updateRoiPct = (field: 'x' | 'y' | 'w' | 'h', pct: number) => {
    if (Number.isNaN(pct)) return;
    setDirty(true);
    setDraft((prev) => {
      if (!prev) return prev;
      let [x1, y1, x2, y2] = prev.camera_roi;
      const w = x2 - x1;
      const h = y2 - y1;
      const val = Math.max(0, Math.min(100, pct)) / 100;
      const minSize = 0.08;
      if (field === 'x') {
        x1 = Math.max(0, Math.min(1 - w, val));
        x2 = x1 + w;
      } else if (field === 'y') {
        y1 = Math.max(0, Math.min(1 - h, val));
        y2 = y1 + h;
      } else if (field === 'w') {
        const nw = Math.max(minSize, Math.min(1 - x1, val));
        x2 = x1 + nw;
      } else if (field === 'h') {
        const nh = Math.max(minSize, Math.min(1 - y1, val));
        y2 = y1 + nh;
      }
      return {
        ...prev,
        camera_roi: [
          Math.round(x1 * 1000) / 1000,
          Math.round(y1 * 1000) / 1000,
          Math.round(x2 * 1000) / 1000,
          Math.round(y2 * 1000) / 1000,
        ],
      };
    });
  };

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
    if (!Number.isFinite(angle) || angle < 0 || angle > 180) {
      setError('Gate test angle must be a valid number within 0°–180°');
      return;
    }
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 8000);
    try {
      const res = await fetch(`${API_BASE}/api/automation/gate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({ color, angle }),
      });
      if (!res.ok) {
        const detail = await res.json().catch(() => ({ detail: res.statusText }));
        setError(String(detail.detail ?? 'Gate test failed'));
      }
    } catch (err) {
      setError(
        err instanceof DOMException && err.name === 'AbortError'
          ? 'Gate test timed out — check backend connection'
          : String(err)
      );
    } finally {
      window.clearTimeout(timeoutId);
    }
  };

  const validateDraft = (s: SystemSettings): string | null => {
    for (const j of s.joints) {
      if (
        !Number.isFinite(j.min_angle) ||
        !Number.isFinite(j.max_angle) ||
        !Number.isFinite(j.home_angle)
      ) {
        return `J${j.id} (${j.name}): Angles must be valid numbers`;
      }
      if (j.min_angle < 0 || j.max_angle > 180 || j.min_angle > j.max_angle) {
        return `J${j.id} (${j.name}): Min must be <= Max within 0°–180°`;
      }
      if (j.home_angle < j.min_angle || j.home_angle > j.max_angle) {
        return `J${j.id} (${j.name}): Home (${j.home_angle}°) must be between ${j.min_angle}° and ${j.max_angle}°`;
      }
    }
    for (const g of GATES) {
      const cfg = s.gates[g.key];
      if (
        !Number.isFinite(cfg.closed_angle) ||
        !Number.isFinite(cfg.open_angle) ||
        cfg.closed_angle < 0 ||
        cfg.closed_angle > 180 ||
        cfg.open_angle < 0 ||
        cfg.open_angle > 180
      ) {
        return `${g.label}: Closed and Open angles must be within 0°–180°`;
      }
    }
    if (!Number.isFinite(s.belt_speed_hz) || s.belt_speed_hz < 100 || s.belt_speed_hz > 3000) {
      return 'Default belt frequency must be between 100 Hz and 3000 Hz';
    }
    if (
      !Array.isArray(s.camera_roi) ||
      s.camera_roi.length !== 4 ||
      !s.camera_roi.every((v) => Number.isFinite(v))
    ) {
      return 'Camera ROI must contain 4 valid coordinates';
    }
    const [x1, y1, x2, y2] = s.camera_roi;
    if (x1 < 0 || y1 < 0 || x2 > 1 || y2 > 1 || x2 - x1 < 0.079 || y2 - y1 < 0.079) {
      return 'Camera ROI must stay within 0%–100% with at least 8% width and height';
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
    if (!draft || saving) return;
    const validationErr = validateDraft(draft);
    if (validationErr) {
      setError(validationErr);
      return;
    }

    setSaving(true);
    setError(null);
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 8000);
    try {
      const res = await fetch(`${API_BASE}/api/settings`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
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
      setError(
        err instanceof DOMException && err.name === 'AbortError'
          ? 'Save timed out — check backend connection'
          : String(err)
      );
    } finally {
      window.clearTimeout(timeoutId);
      setSaving(false);
    }
  };

  const handleReset = async () => {
    if (saving) return;
    setSaving(true);
    setError(null);
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 8000);
    try {
      const res = await fetch(`${API_BASE}/api/settings/reset`, {
        method: 'POST',
        signal: controller.signal,
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({ detail: `${res.status} ${res.statusText}` }));
        setError(formatApiError(body.detail, `Reset failed (${res.status})`));
        return;
      }
      const resetData: SystemSettings = await res.json();
      setDraft(resetData);
      setDirty(false);
      setSavedFlip({
        h: Boolean(resetData.camera_flip_h),
        v: Boolean(resetData.camera_flip_v),
      });
      onSaved(resetData.joints);
    } catch (err) {
      setError(
        err instanceof DOMException && err.name === 'AbortError'
          ? 'Reset timed out — check backend connection'
          : String(err)
      );
    } finally {
      window.clearTimeout(timeoutId);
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
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-modal-title"
        className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-[rgba(237,237,237,0.12)] bg-[#19191b] shadow-[0_20px_48px_rgba(0,0,0,0.6)]"
      >
        {/* Header */}
        <div className="flex h-12 shrink-0 items-center justify-between border-b border-[rgba(237,237,237,0.08)] bg-[#141415] px-4">
          <h2 id="settings-modal-title" className="text-sm font-medium text-[#ededed]">
            Hardware settings
          </h2>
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
                <ArmSlider
                  min={100}
                  max={3000}
                  step={50}
                  value={Math.max(100, Math.min(3000, draft.belt_speed_hz))}
                  ariaLabel="Default belt frequency (100 to 3000 Hz)"
                  onChange={(hz) => {
                    setDirty(true);
                    setDraft((prev) => (prev ? { ...prev, belt_speed_hz: hz } : prev));
                  }}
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

              {/* Section 4: Camera & Detection Sensor */}
              <section className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3 space-y-3">
                <div className="flex items-center justify-between text-xs">
                  <div>
                    <h3 className="font-medium text-[#ededed]">Camera &amp; detection sensor</h3>
                    <p className="text-[#85858b]">
                      Drag or resize the amber bounding box and configure image orientation
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setDirty(true);
                      setDraft((prev) =>
                        prev ? { ...prev, camera_roi: [0.25, 0.2, 0.75, 0.8] } : prev
                      );
                    }}
                    className="h-7 rounded-md border border-[rgba(237,237,237,0.12)] bg-[#19191b] px-2.5 text-xs text-[#a1a1a6] transition-colors duration-150 hover:text-[#ededed]"
                  >
                    Center box
                  </button>
                </div>

                {/* Interactive 4:3 Sensor Bounding Box Canvas */}
                {(() => {
                  const [x1, y1, x2, y2] = draft.camera_roi;
                  // Backend stream already has savedFlip applied; preview delta flip live via CSS
                  const previewFlipX = draft.camera_flip_h !== savedFlip.h;
                  const previewFlipY = draft.camera_flip_v !== savedFlip.v;
                  const startRoiDrag =
                    (mode: 'move' | 'nw' | 'ne' | 'sw' | 'se') =>
                    (e: React.PointerEvent) => {
                      e.preventDefault();
                      e.stopPropagation();
                      roiDragRef.current = {
                        mode,
                        startX: e.clientX,
                        startY: e.clientY,
                        orig: [x1, y1, x2, y2],
                      };
                    };

                  return (
                    <div
                      ref={roiBoxRef}
                      className="relative mx-auto aspect-[4/3] w-full max-w-[440px] select-none overflow-hidden rounded-lg border border-[rgba(237,237,237,0.12)] bg-[#0f0f10]"
                    >
                      {cameraAvailable ? (
                        <MjpegImage
                          src={`${API_BASE}/api/camera/stream`}
                          alt="Camera sensor preview"
                          draggable={false}
                          style={{
                            transform: `scale(${previewFlipX ? -1 : 1}, ${previewFlipY ? -1 : 1})`,
                          }}
                          className="h-full w-full object-fill pointer-events-none"
                        />
                      ) : (
                        <div className="flex h-full w-full items-center justify-center bg-[radial-gradient(rgba(237,237,237,0.08)_1px,transparent_1px)] [background-size:18px_18px] text-xs text-[#85858b]">
                          Camera offline — adjust sensor region freely
                        </div>
                      )}

                      {/* Draggable & Resizable ROI Overlay */}
                      <div
                        onPointerDown={startRoiDrag('move')}
                        style={{
                          left: `${x1 * 100}%`,
                          top: `${y1 * 100}%`,
                          width: `${(x2 - x1) * 100}%`,
                          height: `${(y2 - y1) * 100}%`,
                        }}
                        className="absolute cursor-move border-2 border-[#e5a93c] bg-[#e5a93c]/10 shadow-[0_0_0_9999px_rgba(0,0,0,0.45)]"
                      >
                        {/* Inner 50% color sample guide */}
                        <div className="pointer-events-none absolute inset-[25%] border border-dashed border-[#ededed]/40" />

                        {/* 4 Corner Resize Handles */}
                        <div
                          onPointerDown={startRoiDrag('nw')}
                          className="absolute -left-1.5 -top-1.5 h-3 w-3 cursor-nwse-resize rounded-sm border border-[#141415] bg-[#e5a93c]"
                        />
                        <div
                          onPointerDown={startRoiDrag('ne')}
                          className="absolute -right-1.5 -top-1.5 h-3 w-3 cursor-nesw-resize rounded-sm border border-[#141415] bg-[#e5a93c]"
                        />
                        <div
                          onPointerDown={startRoiDrag('sw')}
                          className="absolute -bottom-1.5 -left-1.5 h-3 w-3 cursor-nesw-resize rounded-sm border border-[#141415] bg-[#e5a93c]"
                        />
                        <div
                          onPointerDown={startRoiDrag('se')}
                          className="absolute -bottom-1.5 -right-1.5 h-3 w-3 cursor-nwse-resize rounded-sm border border-[#141415] bg-[#e5a93c]"
                        />
                      </div>
                    </div>
                  );
                })()}

                {/* Numeric ROI Coordinates */}
                <div className="grid grid-cols-4 gap-2 text-xs">
                  {(
                    [
                      { label: 'X %', field: 'x' as const, val: Math.round(draft.camera_roi[0] * 100) },
                      { label: 'Y %', field: 'y' as const, val: Math.round(draft.camera_roi[1] * 100) },
                      {
                        label: 'W %',
                        field: 'w' as const,
                        val: Math.round((draft.camera_roi[2] - draft.camera_roi[0]) * 100),
                      },
                      {
                        label: 'H %',
                        field: 'h' as const,
                        val: Math.round((draft.camera_roi[3] - draft.camera_roi[1]) * 100),
                      },
                    ]
                  ).map((item) => (
                    <label
                      key={item.field}
                      className="flex items-center justify-between gap-1 text-[#85858b]"
                    >
                      <span>{item.label}</span>
                      <input
                        type="number"
                        min={item.field === 'w' || item.field === 'h' ? 8 : 0}
                        max={100}
                        step={1}
                        value={item.val}
                        onChange={(e) => updateRoiPct(item.field, Number(e.target.value))}
                        aria-label={`Camera ROI ${item.label}`}
                        className="h-7 w-14 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-1.5 text-right font-mono tabular-nums text-[#ededed]"
                      />
                    </label>
                  ))}
                </div>

                {/* Flip Horizontal / Vertical Toggles */}
                <div className="flex flex-wrap items-center gap-4 border-t border-[rgba(237,237,237,0.06)] pt-2.5 text-xs">
                  <label className="flex cursor-pointer items-center gap-2 text-[#a1a1a6] hover:text-[#ededed]">
                    <input
                      type="checkbox"
                      checked={Boolean(draft.camera_flip_h)}
                      onChange={(e) => {
                        setDirty(true);
                        setDraft((prev) =>
                          prev ? { ...prev, camera_flip_h: e.target.checked } : prev
                        );
                      }}
                      className="h-3.5 w-3.5 rounded accent-[#e5a93c]"
                    />
                    <FlipHorizontal2 size={14} strokeWidth={1.5} className="text-[#85858b]" />
                    Flip horizontally
                  </label>

                  <label className="flex cursor-pointer items-center gap-2 text-[#a1a1a6] hover:text-[#ededed]">
                    <input
                      type="checkbox"
                      checked={Boolean(draft.camera_flip_v)}
                      onChange={(e) => {
                        setDirty(true);
                        setDraft((prev) =>
                          prev ? { ...prev, camera_flip_v: e.target.checked } : prev
                        );
                      }}
                      className="h-3.5 w-3.5 rounded accent-[#e5a93c]"
                    />
                    <FlipVertical2 size={14} strokeWidth={1.5} className="text-[#85858b]" />
                    Flip vertically
                  </label>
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
