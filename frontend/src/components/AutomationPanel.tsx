import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  GripVertical,
  Home,
  MoreVertical,
  Pencil,
  Pipette,
  Play,
  Plus,
  RotateCcw,
  Square,
  Trash2,
} from 'lucide-react';
import type {
  ArmPoseStep,
  AutomationConfig,
  AutomationMode,
  AutomationState,
  BottleColor,
  PoseColorFilter,
} from '../types/automation';
import { ArmSlider, InlineNumericValue } from './ArmSlider';

const API_BASE = import.meta.env.VITE_API_BASE ?? '';

const COLORS: { key: BottleColor; label: string; dot: string }[] = [
  { key: 'red', label: 'Red', dot: '#e5484d' },
  { key: 'blue', label: 'Blue', dot: '#4f9cf9' },
  { key: 'yellow', label: 'Yellow', dot: '#e5a93c' },
];

const POSE_COLOR_CYCLE: PoseColorFilter[] = ['all', 'red', 'blue', 'yellow'];
const POSE_COLOR_DOT: Record<PoseColorFilter, string> = {
  all: '#85858b',
  red: '#e5484d',
  blue: '#4f9cf9',
  yellow: '#e5a93c',
};

interface AutomationPanelProps {
  connected: boolean;
  locked: boolean;
  liveAngles?: number[];
  settingsVersion?: number;
  onModeChange?: (mode: AutomationMode) => void;
  onPoseApplied?: (angles: number[]) => void;
  onOpenColorCalibration?: () => void;
}

export function AutomationPanel({
  connected,
  locked,
  liveAngles,
  settingsVersion = 0,
  onModeChange,
  onPoseApplied,
  onOpenColorCalibration,
}: AutomationPanelProps) {
  const [state, setState] = useState<AutomationState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState<string>('');
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const pollInFlightRef = useRef(false);
  const mutatingCountRef = useRef(0);
  const editRevisionRef = useRef(0);
  const latestReqIdRef = useRef(0);
  const beltDraggingRef = useRef(false);
  const saveTimerRef = useRef<number | null>(null);
  const pendingConfigRef = useRef<AutomationConfig | null>(null);
  const mountedRef = useRef(true);
  const activeControllersRef = useRef<Set<AbortController>>(new Set());
  const renameDoneRef = useRef(false);
  const onModeChangeRef = useRef(onModeChange);
  onModeChangeRef.current = onModeChange;
  const onPoseAppliedRef = useRef(onPoseApplied);
  onPoseAppliedRef.current = onPoseApplied;
  const lastReportedModeRef = useRef<AutomationMode | null>(null);

  const reportMode = useCallback((mode: AutomationMode) => {
    if (lastReportedModeRef.current !== mode) {
      lastReportedModeRef.current = mode;
      onModeChangeRef.current?.(mode);
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      beltDraggingRef.current = false;
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
        saveTimerRef.current = null;
      }
      if (pendingConfigRef.current) {
        const toFlush = pendingConfigRef.current;
        pendingConfigRef.current = null;
        void fetch(`${API_BASE}/api/automation/config`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(toFlush),
          keepalive: true,
        }).catch(() => {
          // best-effort flush on unmount
        });
      }
      for (const ctrl of activeControllersRef.current) {
        ctrl.abort();
      }
      activeControllersRef.current.clear();
    };
  }, []);

  useEffect(() => {
    if (!connected || locked) {
      beltDraggingRef.current = false;
    }
  }, [connected, locked]);

  useEffect(() => {
    if (!openMenuId) return;
    const onMouseDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpenMenuId(null);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpenMenuId(null);
    };
    document.addEventListener('mousedown', onMouseDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onMouseDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [openMenuId]);

  const fetchState = useCallback(async () => {
    if (
      pollInFlightRef.current ||
      mutatingCountRef.current > 0 ||
      saveTimerRef.current !== null ||
      beltDraggingRef.current
    ) {
      return;
    }
    const revAtStart = editRevisionRef.current;
    pollInFlightRef.current = true;
    const controller = new AbortController();
    activeControllersRef.current.add(controller);
    try {
      const res = await fetch(`${API_BASE}/api/automation/state`, {
        signal: controller.signal,
      });
      if (
        res.ok &&
        mountedRef.current &&
        mutatingCountRef.current === 0 &&
        saveTimerRef.current === null &&
        !beltDraggingRef.current &&
        editRevisionRef.current === revAtStart
      ) {
        const data: AutomationState = await res.json();
        if (
          mountedRef.current &&
          mutatingCountRef.current === 0 &&
          saveTimerRef.current === null &&
          !beltDraggingRef.current &&
          editRevisionRef.current === revAtStart
        ) {
          setState(data);
          reportMode(data.config.mode);
          setError(null);
        }
      }
    } catch {
      // ignore transient network errors and unmount aborts
    } finally {
      activeControllersRef.current.delete(controller);
      pollInFlightRef.current = false;
    }
  }, [reportMode]);

  useEffect(() => {
    void fetchState();
    const timer = window.setInterval(fetchState, 600);
    return () => window.clearInterval(timer);
  }, [fetchState, settingsVersion]);

  const callApi = async (path: string, init?: RequestInit) => {
    const reqId = ++latestReqIdRef.current;
    editRevisionRef.current += 1;
    mutatingCountRef.current += 1;
    setBusy(true);
    setError(null);
    const controller = new AbortController();
    activeControllersRef.current.add(controller);
    const timeoutId = window.setTimeout(() => controller.abort(), 8000);
    let timedOut = false;
    const timeoutWrapper = window.setTimeout(() => {
      timedOut = true;
    }, 7990);
    try {
      const res = await fetch(`${API_BASE}${path}`, {
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        ...init,
      });
      if (!mountedRef.current) return;
      if (!res.ok) {
        const detail = await res.json().catch(() => ({ detail: res.statusText }));
        if (mountedRef.current && reqId === latestReqIdRef.current) {
          setError(String(detail.detail ?? 'Request failed'));
        }
        return;
      }
      const data = await res.json();
      if (!mountedRef.current || reqId !== latestReqIdRef.current) return;
      if (path.startsWith('/api/automation/test-pose/') && Array.isArray(data.angles)) {
        onPoseAppliedRef.current?.(data.angles as number[]);
      }
      if (data.config) {
        const nextState = data as AutomationState;
        setState(nextState);
        reportMode(nextState.config.mode);
      } else if (data.state) {
        const nextState = data.state as AutomationState;
        setState(nextState);
        reportMode(nextState.config.mode);
      } else {
        // Defer refresh until after this mutation decrements mutatingCountRef
        window.setTimeout(() => {
          if (mountedRef.current) void fetchState();
        }, 0);
      }
    } catch (err) {
      if (!mountedRef.current) return;
      if (reqId === latestReqIdRef.current) {
        setError(
          err instanceof DOMException && err.name === 'AbortError'
            ? timedOut
              ? 'Request timed out — check backend connection'
              : 'Request cancelled'
            : String(err)
        );
      }
    } finally {
      window.clearTimeout(timeoutId);
      window.clearTimeout(timeoutWrapper);
      activeControllersRef.current.delete(controller);
      mutatingCountRef.current = Math.max(0, mutatingCountRef.current - 1);
      if (mountedRef.current) {
        setBusy(mutatingCountRef.current > 0);
      }
    }
  };

  const saveConfig = (next: AutomationConfig, debounceMs = 0) => {
    editRevisionRef.current += 1;
    if (saveTimerRef.current !== null) {
      window.clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
    const send = () => {
      pendingConfigRef.current = null;
      void callApi('/api/automation/config', {
        method: 'PUT',
        body: JSON.stringify(next),
      });
    };
    if (debounceMs > 0) {
      pendingConfigRef.current = next;
      saveTimerRef.current = window.setTimeout(() => {
        saveTimerRef.current = null;
        send();
      }, debounceMs);
    } else {
      pendingConfigRef.current = null;
      send();
    }
  };

  if (!state) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-[#85858b]">
        Loading automation state...
      </div>
    );
  }

  const cfg = state.config;
  const disabled = !connected || locked || busy;
  const armSequence: ArmPoseStep[] = cfg.arm_sequence ?? [];

  const updateArmSequence = (nextSeq: ArmPoseStep[]) => {
    setState((prev) =>
      prev ? { ...prev, config: { ...prev.config, arm_sequence: nextSeq } } : prev
    );
    saveConfig({ ...cfg, arm_sequence: nextSeq });
  };

  const handleAddPose = () => {
    const angles =
      liveAngles && liveAngles.length === 6
        ? liveAngles.map((a) => Math.round(a * 10) / 10)
        : [90, 130, 180, 0, 90, 75];
    const newStep: ArmPoseStep = {
      id: `pose_${Date.now().toString(36)}`,
      name: `Pose ${armSequence.length + 1}`,
      angles,
      color: 'all',
      delay_after_s: 0,
    };
    updateArmSequence([...armSequence, newStep]);
  };

  const handlePoseDelayChange = (id: string, rawVal: number) => {
    if (Number.isNaN(rawVal)) return;
    const clamped = Math.round(Math.max(0, Math.min(15, rawVal)) * 10) / 10;
    const nextSeq = armSequence.map((s) => (s.id === id ? { ...s, delay_after_s: clamped } : s));
    setState((prev) =>
      prev ? { ...prev, config: { ...prev.config, arm_sequence: nextSeq } } : prev
    );
    saveConfig({ ...cfg, arm_sequence: nextSeq }, 250);
  };

  const handleMovePose = (fromIdx: number, toIdx: number) => {
    if (toIdx < 0 || toIdx >= armSequence.length || fromIdx === toIdx) return;
    const next = [...armSequence];
    const [moved] = next.splice(fromIdx, 1);
    next.splice(toIdx, 0, moved);
    updateArmSequence(next);
  };

  const handleDeletePose = (id: string) => {
    setOpenMenuId(null);
    updateArmSequence(armSequence.filter((s) => s.id !== id));
  };

  const handleStartRename = (step: ArmPoseStep) => {
    setOpenMenuId(null);
    renameDoneRef.current = false;
    setRenamingId(step.id);
    setRenameDraft(step.name);
  };

  const handleCommitRename = (id: string) => {
    if (renameDoneRef.current) return;
    renameDoneRef.current = true;
    const trimmed = renameDraft.trim();
    setRenamingId(null);
    if (!trimmed) return;
    updateArmSequence(
      armSequence.map((s) => (s.id === id ? { ...s, name: trimmed } : s))
    );
  };

  const handleCancelRename = () => {
    if (renameDoneRef.current) return;
    renameDoneRef.current = true;
    setRenamingId(null);
  };

  const handleCyclePoseColor = (step: ArmPoseStep) => {
    if (state.running) return;
    const idx = POSE_COLOR_CYCLE.indexOf(step.color);
    const nextColor = POSE_COLOR_CYCLE[(idx + 1) % POSE_COLOR_CYCLE.length];
    updateArmSequence(
      armSequence.map((s) => (s.id === step.id ? { ...s, color: nextColor } : s))
    );
  };

  const handleModeChange = (mode: AutomationMode) => {
    if (state.running) return;
    saveConfig({ ...cfg, mode });
  };

  const handleGateTimingChange = (
    color: BottleColor,
    field: 'travel_delay_s' | 'hold_duration_s',
    val: number
  ) => {
    if (state.running || Number.isNaN(val)) return;
    const clamped =
      field === 'travel_delay_s'
        ? Math.max(0, Math.min(20, val))
        : Math.max(0.2, Math.min(15, val));
    const nextCfg = {
      ...cfg,
      gates: {
        ...cfg.gates,
        [color]: { ...cfg.gates[color], [field]: clamped },
      },
    };
    setState((prev) => (prev ? { ...prev, config: nextCfg } : prev));
    saveConfig(nextCfg, 250);
  };

  return (
    <div className="flex flex-1 min-h-0 flex-col gap-3 overflow-y-auto pr-0.5">
      {/* Mode Switcher */}
      <div className="flex h-8 shrink-0 items-center rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-1">
        <button
          type="button"
          disabled={state.running}
          onClick={() => handleModeChange('sorting')}
          className={`flex-1 h-6 rounded-[5px] text-xs font-medium transition-colors duration-150 disabled:opacity-50 ${
            cfg.mode === 'sorting'
              ? 'bg-[#232325] text-[#ededed] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
              : 'text-[#85858b] hover:text-[#ededed]'
          }`}
        >
          Sorting servos
        </button>
        <button
          type="button"
          disabled={state.running}
          onClick={() => handleModeChange('arm_pick')}
          className={`flex-1 h-6 rounded-[5px] text-xs font-medium transition-colors duration-150 disabled:opacity-50 ${
            cfg.mode === 'arm_pick'
              ? 'bg-[#232325] text-[#e5a93c] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
              : 'text-[#85858b] hover:text-[#ededed]'
          }`}
        >
          Robotic arm
        </button>
      </div>

      {/* Start / Stop + Live Phase & Counters */}
      <div className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3 space-y-2">
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="text-xs text-[#85858b]">Status</div>
            <div className="truncate font-mono text-xs text-[#ededed]">{state.phase}</div>
          </div>

          {state.running ? (
            <button
              type="button"
              onClick={() => void callApi('/api/automation/stop', { method: 'POST' })}
              className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg bg-[#e5484d] px-3 text-xs font-medium text-[#ededed] transition-colors duration-150 hover:bg-[#ec5d62]"
            >
              <Square size={14} strokeWidth={1.5} />
              Stop
            </button>
          ) : (
            <button
              type="button"
              disabled={disabled}
              onClick={() => void callApi('/api/automation/start', { method: 'POST' })}
              className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg bg-[#e5a93c] px-3 text-xs font-medium text-[#141415] transition-colors duration-150 hover:bg-[#edb854] disabled:opacity-40"
            >
              <Play size={14} strokeWidth={1.5} />
              Start
            </button>
          )}
        </div>

        <div className="flex items-center justify-between border-t border-[rgba(237,237,237,0.06)] pt-2 text-xs">
          <div className="flex items-center gap-3 font-mono tabular-nums">
            {COLORS.map((c) => (
              <span key={c.key} className="inline-flex items-center gap-1.5 text-[#ededed]">
                <span className="h-2 w-2 rounded-full" style={{ backgroundColor: c.dot }} />
                {state.counts[c.key]}
              </span>
            ))}
          </div>
          <button
            type="button"
            onClick={() => void callApi('/api/automation/reset-counts', { method: 'POST' })}
            title="Reset bottle counters"
            className="inline-flex items-center gap-1 text-xs text-[#85858b] hover:text-[#ededed]"
          >
            <RotateCcw size={13} strokeWidth={1.5} />
            Reset
          </button>
        </div>
      </div>

      {/* Manual Conveyor Belt & Gate Controls */}
      <div className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3 space-y-2">
        <div className="flex items-center justify-between text-xs">
          <span className="text-[#a1a1a6]">Conveyor belt</span>
          <InlineNumericValue
            value={cfg.belt_speed_hz}
            min={100}
            max={3000}
            step={50}
            decimals={0}
            unit="Hz"
            unitGap
            disabled={disabled}
            ariaLabel="Conveyor belt frequency"
            className="text-[#ededed]"
            onCommit={(hz) => {
              setState((prev) =>
                prev ? { ...prev, config: { ...prev.config, belt_speed_hz: hz } } : prev
              );
              void callApi('/api/automation/belt', {
                method: 'POST',
                body: JSON.stringify({
                  running: state.belt_running,
                  speed_hz: hz,
                  direction: state.belt_direction,
                }),
              });
            }}
          />
        </div>
        <ArmSlider
          min={100}
          max={3000}
          step={50}
          value={cfg.belt_speed_hz}
          disabled={disabled}
          ariaLabel="Conveyor belt frequency (100 to 3000 Hz)"
          onChange={(hz) => {
            beltDraggingRef.current = true;
            editRevisionRef.current += 1;
            setState((prev) =>
              prev ? { ...prev, config: { ...prev.config, belt_speed_hz: hz } } : prev
            );
          }}
          onCommit={(hz) => {
            beltDraggingRef.current = false;
            void callApi('/api/automation/belt', {
              method: 'POST',
              body: JSON.stringify({
                running: state.belt_running,
                speed_hz: hz,
                direction: state.belt_direction,
              }),
            });
          }}
        />
        <div className="grid grid-cols-3 gap-1.5 pt-1">
          <button
            type="button"
            disabled={disabled}
            onClick={() =>
              void callApi('/api/automation/belt', {
                method: 'POST',
                body: JSON.stringify({ running: true, speed_hz: cfg.belt_speed_hz, direction: 1 }),
              })
            }
            className={`h-7 rounded-md border text-xs font-medium transition-colors duration-150 disabled:opacity-40 ${
              state.belt_running && state.belt_direction >= 0
                ? 'border-[#e5a93c]/50 bg-[#232325] text-[#e5a93c]'
                : 'border-[rgba(237,237,237,0.08)] bg-[#19191b] text-[#a1a1a6] hover:text-[#ededed]'
            }`}
          >
            Forward
          </button>
          <button
            type="button"
            disabled={disabled}
            onClick={() =>
              void callApi('/api/automation/belt', {
                method: 'POST',
                body: JSON.stringify({
                  running: false,
                  speed_hz: cfg.belt_speed_hz,
                  direction: state.belt_direction >= 0 ? 1 : -1,
                }),
              })
            }
            className={`h-7 rounded-md border text-xs font-medium transition-colors duration-150 disabled:opacity-40 ${
              !state.belt_running
                ? 'border-[rgba(237,237,237,0.16)] bg-[#232325] text-[#ededed]'
                : 'border-[rgba(237,237,237,0.08)] bg-[#19191b] text-[#a1a1a6] hover:text-[#ededed]'
            }`}
          >
            Stop
          </button>
          <button
            type="button"
            disabled={disabled}
            onClick={() =>
              void callApi('/api/automation/belt', {
                method: 'POST',
                body: JSON.stringify({ running: true, speed_hz: cfg.belt_speed_hz, direction: -1 }),
              })
            }
            className={`h-7 rounded-md border text-xs font-medium transition-colors duration-150 disabled:opacity-40 ${
              state.belt_running && state.belt_direction < 0
                ? 'border-[#e5a93c]/50 bg-[#232325] text-[#e5a93c]'
                : 'border-[rgba(237,237,237,0.08)] bg-[#19191b] text-[#a1a1a6] hover:text-[#ededed]'
            }`}
          >
            Reverse
          </button>
        </div>
      </div>

      {/* Mode-Specific Calibration */}
      {cfg.mode === 'sorting' ? (
        <div className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="text-[#a1a1a6]">Sorting gates</span>
            <span className="font-mono text-[#85858b]">Delay / Hold (s)</span>
          </div>

          {COLORS.map((c) => {
            const g = cfg.gates[c.key];
            const currentAngle = state.gates[c.key] ?? g.closed_angle;
            const isOpen =
              Math.abs(currentAngle - g.open_angle) <
              Math.abs(currentAngle - g.closed_angle);
            return (
              <div
                key={c.key}
                className="flex items-center justify-between gap-2 border-t border-[rgba(237,237,237,0.06)] pt-2"
              >
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() =>
                    void callApi('/api/automation/gate', {
                      method: 'POST',
                      body: JSON.stringify({
                        color: c.key,
                        angle: isOpen ? g.closed_angle : g.open_angle,
                      }),
                    })
                  }
                  className={`inline-flex h-7 w-20 items-center justify-center gap-1.5 rounded-md border text-xs font-medium transition-colors duration-150 disabled:opacity-40 ${
                    isOpen
                      ? 'border-[#e5a93c]/50 bg-[#232325] text-[#ededed]'
                      : 'border-[rgba(237,237,237,0.08)] bg-[#19191b] text-[#a1a1a6] hover:text-[#ededed]'
                  }`}
                >
                  <span className="h-2 w-2 rounded-full" style={{ backgroundColor: c.dot }} />
                  {c.label}
                </button>

                <div className="flex items-center gap-1.5 font-mono text-xs">
                  <input
                    type="number"
                    step={0.1}
                    min={0}
                    max={20}
                    disabled={state.running}
                    value={g.travel_delay_s}
                    onChange={(e) =>
                      handleGateTimingChange(c.key, 'travel_delay_s', parseFloat(e.target.value))
                    }
                    aria-label={`${c.label} travel delay`}
                    className="h-7 w-14 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-1.5 text-right tabular-nums text-[#ededed] disabled:opacity-50"
                  />
                  <input
                    type="number"
                    step={0.1}
                    min={0.2}
                    max={15}
                    disabled={state.running}
                    value={g.hold_duration_s}
                    onChange={(e) =>
                      handleGateTimingChange(c.key, 'hold_duration_s', parseFloat(e.target.value))
                    }
                    aria-label={`${c.label} hold duration`}
                    className="h-7 w-14 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-1.5 text-right tabular-nums text-[#ededed] disabled:opacity-50"
                  />
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3 space-y-2.5">
          {/* Configurable Pre-Action Delay & Sequence Motion Speed */}
          <div className="grid grid-cols-2 gap-2 text-xs">
            <label
              htmlFor="arm-pre-action-delay"
              className="flex items-center justify-between gap-1 text-[#a1a1a6]"
            >
              <span>Delay (s)</span>
              <input
                id="arm-pre-action-delay"
                type="number"
                step={0.1}
                min={0}
                max={30}
                disabled={state.running}
                value={cfg.pick_align_delay_s}
                onChange={(e) => {
                  const v = parseFloat(e.target.value);
                  if (!Number.isNaN(v)) {
                    const clamped = Math.max(0, Math.min(30, v));
                    setState((prev) =>
                      prev
                        ? { ...prev, config: { ...prev.config, pick_align_delay_s: clamped } }
                        : prev
                    );
                    saveConfig({ ...cfg, pick_align_delay_s: clamped }, 250);
                  }
                }}
                aria-label="Delay before acting in seconds"
                title="Delay before acting after bottle detection (seconds)"
                className="h-7 w-14 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-1.5 text-right font-mono tabular-nums text-[#ededed] disabled:opacity-50"
              />
            </label>

            <label
              htmlFor="arm-sequence-speed"
              className="flex items-center justify-between gap-1 text-[#a1a1a6]"
            >
              <span>Speed (°/s)</span>
              <input
                id="arm-sequence-speed"
                type="number"
                step={5}
                min={10}
                max={180}
                disabled={state.running}
                value={cfg.arm_speed_dps}
                onChange={(e) => {
                  const v = parseFloat(e.target.value);
                  if (!Number.isNaN(v)) {
                    const clamped = Math.max(10, Math.min(180, v));
                    setState((prev) =>
                      prev
                        ? { ...prev, config: { ...prev.config, arm_speed_dps: clamped } }
                        : prev
                    );
                    saveConfig({ ...cfg, arm_speed_dps: clamped }, 250);
                  }
                }}
                aria-label="Sequence motion speed in degrees per second"
                title="Robotic arm motion speed during automation sequence (10–180 °/s)"
                className="h-7 w-14 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-1.5 text-right font-mono tabular-nums text-[#ededed] disabled:opacity-50"
              />
            </label>
          </div>

          <div className="flex items-center justify-between border-t border-[rgba(237,237,237,0.06)] pt-2 text-xs">
            <span className="text-[#a1a1a6]">Arm pose sequence</span>
            <div className="flex items-center gap-2">
              <span className="font-mono text-[10px] text-[#85858b]" title="Pause duration after each pose">
                Wait (s)
              </span>
              <button
                type="button"
                disabled={state.running || busy}
                onClick={handleAddPose}
                className="inline-flex h-6 items-center gap-1 rounded-md border border-[rgba(237,237,237,0.14)] bg-[#232325] px-2 text-xs font-medium text-[#ededed] transition-colors duration-150 hover:bg-[#2c2c30] disabled:opacity-40"
              >
                <Plus size={12} strokeWidth={1.75} />
                Add pose
              </button>
            </div>
          </div>

          <div className="space-y-1">
            {/* Pinned Special Automation Home Pose (played on Start & after sequence; cannot be deleted or reordered) */}
            <div
              title="Played automatically when Start is pressed and after each pick sequence"
              className="flex items-center justify-between gap-1.5 rounded-md border border-[#e5a93c]/25 bg-[#19191b] px-2 py-1.5 text-xs"
            >
              <div className="flex min-w-0 flex-1 items-center gap-1.5">
                <Home size={13} strokeWidth={1.75} className="shrink-0 text-[#e5a93c]" />
                <span className="truncate font-medium text-[#ededed]">Home</span>
              </div>

              <div className="flex shrink-0 items-center gap-1 pr-7">
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() =>
                    void callApi('/api/automation/test-pose/arm_home', { method: 'POST' })
                  }
                  className="h-6 rounded border border-[rgba(237,237,237,0.08)] bg-[#141415] px-2 text-[11px] text-[#a1a1a6] transition-colors duration-150 hover:text-[#ededed] disabled:opacity-40"
                >
                  Go
                </button>
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() =>
                    void callApi('/api/automation/teach/arm_home', { method: 'POST' })
                  }
                  className="h-6 rounded border border-[rgba(237,237,237,0.16)] bg-[#232325] px-2 text-[11px] font-medium text-[#ededed] transition-colors duration-150 hover:bg-[#2c2c30] disabled:opacity-40"
                >
                  Save
                </button>
              </div>
            </div>

            {armSequence.length === 0 ? (
              <div className="rounded-md border border-dashed border-[rgba(237,237,237,0.08)] py-3 text-center text-xs text-[#85858b]">
                No sequence poses yet. Click Add pose to capture the current arm position.
              </div>
            ) : (
              armSequence.map((step, idx) => {
                const isMenuOpen = openMenuId === step.id;
                const isRenaming = renamingId === step.id;
                const isDropTarget = dragOverIndex === idx && dragIndex !== null && dragIndex !== idx;
                const flipMenuUp = armSequence.length > 1 && idx >= armSequence.length - 2;

                return (
                  <div
                    key={step.id}
                    draggable={!state.running && !busy && !isRenaming}
                    onDragStart={(e) => {
                      if (
                        state.running ||
                        busy ||
                        (e.target as HTMLElement).closest('input, button')
                      ) {
                        e.preventDefault();
                        return;
                      }
                      setDragIndex(idx);
                      e.dataTransfer.effectAllowed = 'move';
                      e.dataTransfer.setData('text/plain', String(idx));
                    }}
                    onDragOver={(e) => {
                      if (state.running || busy) return;
                      e.preventDefault();
                      e.dataTransfer.dropEffect = 'move';
                      if (dragOverIndex !== idx) setDragOverIndex(idx);
                    }}
                    onDragLeave={(e) => {
                      if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
                      if (dragOverIndex === idx) setDragOverIndex(null);
                    }}
                    onDrop={(e) => {
                      e.preventDefault();
                      if (state.running || busy) return;
                      if (dragIndex !== null && dragIndex !== idx) {
                        handleMovePose(dragIndex, idx);
                      }
                      setDragIndex(null);
                      setDragOverIndex(null);
                    }}
                    onDragEnd={() => {
                      setDragIndex(null);
                      setDragOverIndex(null);
                    }}
                    className={`relative flex items-center justify-between gap-1.5 rounded-md border px-1.5 py-1.5 text-xs transition-colors duration-150 ${
                      isDropTarget
                        ? 'border-[#e5a93c] bg-[#232325]'
                        : dragIndex === idx
                          ? 'border-[rgba(237,237,237,0.16)] bg-[#19191b] opacity-60'
                          : 'border-[rgba(237,237,237,0.06)] bg-[#19191b]/70 hover:border-[rgba(237,237,237,0.12)]'
                    }`}
                  >
                    <div className="flex min-w-0 flex-1 items-center gap-1.5">
                      <span
                        title="Drag to reorder"
                        className="cursor-grab text-[#85858b] hover:text-[#ededed] active:cursor-grabbing"
                      >
                        <GripVertical size={13} strokeWidth={1.5} />
                      </span>

                      <button
                        type="button"
                        disabled={state.running}
                        onClick={() => handleCyclePoseColor(step)}
                        title={`Bottle filter: ${step.color.toUpperCase()} (click to cycle All / Red / Blue / Yellow)`}
                        aria-label={`Color filter for ${step.name}: ${step.color}`}
                        className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full hover:bg-[#232325] disabled:opacity-50"
                      >
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{ backgroundColor: POSE_COLOR_DOT[step.color] }}
                        />
                      </button>

                      {isRenaming ? (
                        <input
                          type="text"
                          autoFocus
                          value={renameDraft}
                          onChange={(e) => setRenameDraft(e.target.value)}
                          onBlur={() => handleCommitRename(step.id)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') {
                              e.preventDefault();
                              handleCommitRename(step.id);
                            } else if (e.key === 'Escape') {
                              e.preventDefault();
                              handleCancelRename();
                            }
                          }}
                          aria-label="Rename pose"
                          className="h-6 min-w-0 flex-1 rounded border border-[#e5a93c]/60 bg-[#141415] px-1.5 text-xs text-[#ededed] focus:outline-none"
                        />
                      ) : (
                        <span className="truncate text-[#ededed]" title={step.name}>
                          {step.name}
                        </span>
                      )}
                    </div>

                    <div className="flex shrink-0 items-center gap-1">
                      <input
                        type="number"
                        step={0.1}
                        min={0}
                        max={15}
                        disabled={state.running}
                        value={step.delay_after_s ?? 0}
                        onChange={(e) =>
                          handlePoseDelayChange(step.id, parseFloat(e.target.value))
                        }
                        aria-label={`Delay after ${step.name} in seconds`}
                        title="Delay after this movement (seconds, 0 = none)"
                        className="h-6 w-11 rounded border border-[rgba(237,237,237,0.08)] bg-[#141415] px-1 text-right font-mono text-[11px] tabular-nums text-[#ededed] disabled:opacity-50"
                      />
                      <button
                        type="button"
                        disabled={disabled}
                        onClick={() =>
                          void callApi(`/api/automation/test-pose/${step.id}`, { method: 'POST' })
                        }
                        className="h-6 rounded border border-[rgba(237,237,237,0.08)] bg-[#141415] px-2 text-[11px] text-[#a1a1a6] transition-colors duration-150 hover:text-[#ededed] disabled:opacity-40"
                      >
                        Go
                      </button>
                      <button
                        type="button"
                        disabled={disabled}
                        onClick={() =>
                          void callApi(`/api/automation/teach/${step.id}`, { method: 'POST' })
                        }
                        className="h-6 rounded border border-[rgba(237,237,237,0.16)] bg-[#232325] px-2 text-[11px] font-medium text-[#ededed] transition-colors duration-150 hover:bg-[#2c2c30] disabled:opacity-40"
                      >
                        Save
                      </button>

                      <div className="relative" ref={isMenuOpen ? menuRef : null}>
                        <button
                          type="button"
                          disabled={state.running}
                          onClick={() => setOpenMenuId(isMenuOpen ? null : step.id)}
                          aria-label={`Pose options for ${step.name}`}
                          title="Pose options"
                          className="inline-flex h-6 w-6 items-center justify-center rounded text-[#85858b] transition-colors duration-150 hover:bg-[#232325] hover:text-[#ededed] disabled:opacity-40"
                        >
                          <MoreVertical size={14} strokeWidth={1.5} />
                        </button>

                        {isMenuOpen && (
                          <div
                            className={`absolute right-0 z-30 w-36 rounded-lg border border-[rgba(237,237,237,0.14)] bg-[#19191b] p-1 shadow-[0_8px_24px_rgba(0,0,0,0.55)] ${
                              flipMenuUp ? 'bottom-7' : 'top-7'
                            }`}
                          >
                            <button
                              type="button"
                              onClick={() => handleStartRename(step)}
                              className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-[#ededed] transition-colors duration-150 hover:bg-[#232325]"
                            >
                              <Pencil size={12} strokeWidth={1.5} className="text-[#a1a1a6]" />
                              Rename
                            </button>
                            <button
                              type="button"
                              disabled={idx === 0}
                              onClick={() => {
                                setOpenMenuId(null);
                                handleMovePose(idx, idx - 1);
                              }}
                              className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-[#ededed] transition-colors duration-150 hover:bg-[#232325] disabled:opacity-35"
                            >
                              <ArrowUp size={12} strokeWidth={1.5} className="text-[#a1a1a6]" />
                              Move Up
                            </button>
                            <button
                              type="button"
                              disabled={idx === armSequence.length - 1}
                              onClick={() => {
                                setOpenMenuId(null);
                                handleMovePose(idx, idx + 1);
                              }}
                              className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-[#ededed] transition-colors duration-150 hover:bg-[#232325] disabled:opacity-35"
                            >
                              <ArrowDown size={12} strokeWidth={1.5} className="text-[#a1a1a6]" />
                              Move Down
                            </button>
                            <div className="my-1 h-px bg-[rgba(237,237,237,0.08)]" />
                            <button
                              type="button"
                              onClick={() => handleDeletePose(step.id)}
                              className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-[#e5484d] transition-colors duration-150 hover:bg-[#e5484d]/15"
                            >
                              <Trash2 size={12} strokeWidth={1.5} />
                              Delete
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      )}

      {/* Dedicated Color Calibration Modal Trigger */}
      <button
        type="button"
        disabled={!connected}
        onClick={() => onOpenColorCalibration?.()}
        className="inline-flex h-9 shrink-0 items-center justify-center gap-2 rounded-lg border border-[rgba(237,237,237,0.12)] bg-[#141415] px-3 text-xs font-medium text-[#ededed] transition-colors duration-150 hover:border-[rgba(237,237,237,0.2)] hover:bg-[#232325] disabled:opacity-40"
      >
        <Pipette size={15} strokeWidth={1.5} className="text-[#e5a93c]" />
        Color calibration
      </button>

      {error && (
        <div className="rounded-lg border border-[#e5484d]/30 bg-[#e5484d]/10 px-3 py-2 text-xs text-[#e5484d]">
          {error}
        </div>
      )}
    </div>
  );
}
