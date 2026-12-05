import { useCallback, useEffect, useState } from 'react';
import { Play, RotateCcw, Square } from 'lucide-react';
import type {
  ArmPickPoses,
  AutomationConfig,
  AutomationMode,
  AutomationState,
  BottleColor,
} from '../types/automation';

const API_BASE = import.meta.env.VITE_API_BASE ?? '';

const COLORS: { key: BottleColor; label: string; dot: string }[] = [
  { key: 'red', label: 'Red', dot: '#e5484d' },
  { key: 'blue', label: 'Blue', dot: '#4f9cf9' },
  { key: 'yellow', label: 'Yellow', dot: '#e5a93c' },
];

const POSE_ITEMS: { key: keyof ArmPickPoses; label: string }[] = [
  { key: 'pick_approach', label: 'Pick approach' },
  { key: 'pick_grasp', label: 'Pick grasp' },
  { key: 'safe_lift', label: 'Safe lift' },
  { key: 'drop_red', label: 'Drop red' },
  { key: 'drop_blue', label: 'Drop blue' },
  { key: 'drop_yellow', label: 'Drop yellow' },
];

interface AutomationPanelProps {
  connected: boolean;
  locked: boolean;
  settingsVersion?: number;
  onModeChange?: (mode: AutomationMode) => void;
}

export function AutomationPanel({
  connected,
  locked,
  settingsVersion = 0,
  onModeChange,
}: AutomationPanelProps) {
  const [state, setState] = useState<AutomationState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const fetchState = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/automation/state`);
      if (res.ok) {
        const data: AutomationState = await res.json();
        setState(data);
        onModeChange?.(data.config.mode);
        setError(null);
      }
    } catch {
      // ignore transient network errors
    }
  }, []);

  useEffect(() => {
    void fetchState();
    const timer = window.setInterval(fetchState, 600);
    return () => window.clearInterval(timer);
  }, [fetchState, settingsVersion]);

  const callApi = async (path: string, init?: RequestInit) => {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch(`${API_BASE}${path}`, {
        headers: { 'Content-Type': 'application/json' },
        ...init,
      });
      if (!res.ok) {
        const detail = await res.json().catch(() => ({ detail: res.statusText }));
        setError(String(detail.detail ?? 'Request failed'));
        return;
      }
      const data = await res.json();
      if (data.config) {
        setState(data as AutomationState);
      } else if (data.state) {
        setState(data.state as AutomationState);
      } else {
        await fetchState();
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const saveConfig = (next: AutomationConfig) => {
    void callApi('/api/automation/config', {
      method: 'PUT',
      body: JSON.stringify(next),
    });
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

  const handleModeChange = (mode: AutomationMode) => {
    if (state.running) return;
    onModeChange?.(mode);
    saveConfig({ ...cfg, mode });
  };

  const handleGateTimingChange = (
    color: BottleColor,
    field: 'travel_delay_s' | 'hold_duration_s',
    val: number
  ) => {
    if (Number.isNaN(val)) return;
    saveConfig({
      ...cfg,
      gates: {
        ...cfg.gates,
        [color]: { ...cfg.gates[color], [field]: Math.max(0, val) },
      },
    });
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
          <span className="font-mono tabular-nums text-[#ededed]">{cfg.belt_speed_hz} Hz</span>
        </div>
        <input
          type="range"
          min={100}
          max={3000}
          step={50}
          value={cfg.belt_speed_hz}
          disabled={disabled}
          onChange={(e) => {
            const hz = Number(e.target.value);
            setState((prev) =>
              prev ? { ...prev, config: { ...prev.config, belt_speed_hz: hz } } : prev
            );
          }}
          onMouseUp={(e) => {
            const hz = Number((e.target as HTMLInputElement).value);
            void callApi('/api/automation/belt', {
              method: 'POST',
              body: JSON.stringify({
                running: state.belt_running,
                speed_hz: hz,
                direction: state.belt_direction,
              }),
            });
          }}
          className="arm-slider w-full"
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
                body: JSON.stringify({ running: false, speed_hz: cfg.belt_speed_hz, direction: 1 }),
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
                    value={g.travel_delay_s}
                    onChange={(e) =>
                      handleGateTimingChange(c.key, 'travel_delay_s', parseFloat(e.target.value))
                    }
                    aria-label={`${c.label} travel delay`}
                    className="h-7 w-14 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-1.5 text-right tabular-nums text-[#ededed]"
                  />
                  <input
                    type="number"
                    step={0.1}
                    min={0.2}
                    max={15}
                    value={g.hold_duration_s}
                    onChange={(e) =>
                      handleGateTimingChange(c.key, 'hold_duration_s', parseFloat(e.target.value))
                    }
                    aria-label={`${c.label} hold duration`}
                    className="h-7 w-14 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-1.5 text-right tabular-nums text-[#ededed]"
                  />
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="text-[#a1a1a6]">Arm pose calibration</span>
            <span className="text-[#85858b]">Move arm, then Save</span>
          </div>

          {POSE_ITEMS.map((item) => (
            <div
              key={item.key}
              className="flex items-center justify-between gap-2 border-t border-[rgba(237,237,237,0.06)] pt-2 text-xs"
            >
              <span className="text-[#ededed]">{item.label}</span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() =>
                    void callApi(`/api/automation/test-pose/${item.key}`, { method: 'POST' })
                  }
                  className="h-7 rounded-md border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2.5 text-xs text-[#a1a1a6] transition-colors duration-150 hover:text-[#ededed] disabled:opacity-40"
                >
                  Go
                </button>
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() =>
                    void callApi(`/api/automation/teach/${item.key}`, { method: 'POST' })
                  }
                  className="h-7 rounded-md border border-[rgba(237,237,237,0.16)] bg-[#232325] px-2.5 text-xs font-medium text-[#ededed] transition-colors duration-150 hover:bg-[#2c2c30] disabled:opacity-40"
                >
                  Save
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Color & ROI Calibration */}
      <div className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3 space-y-2">
        <div className="flex items-center justify-between text-xs">
          <span className="text-[#a1a1a6]">Color calibration</span>
          <button
            type="button"
            disabled={busy}
            onClick={() => void callApi('/api/automation/reset-colors', { method: 'POST' })}
            className="text-xs text-[#85858b] hover:text-[#ededed] disabled:opacity-40"
          >
            Defaults
          </button>
        </div>
        <p className="text-xs text-[#85858b]">
          Center bottle in ROI box, then sample
        </p>
        <div className="grid grid-cols-3 gap-1.5">
          {COLORS.map((c) => (
            <button
              key={c.key}
              type="button"
              disabled={!connected || busy}
              onClick={() =>
                void callApi(`/api/automation/calibrate-color/${c.key}`, { method: 'POST' })
              }
              className="inline-flex h-7 items-center justify-center gap-1.5 rounded-md border border-[rgba(237,237,237,0.12)] bg-[#19191b] text-xs font-medium text-[#ededed] transition-colors duration-150 hover:bg-[#232325] disabled:opacity-40"
            >
              <span className="h-2 w-2 rounded-full" style={{ backgroundColor: c.dot }} />
              {c.label}
            </button>
          ))}
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-[rgba(237,237,237,0.06)] pt-2 text-xs">
          <label className="flex items-center gap-1.5 text-[#85858b]">
            ROI
            <input
              type="number"
              min={20}
              max={95}
              step={5}
              value={Math.round(((cfg.roi[2] ?? 0.75) - (cfg.roi[0] ?? 0.25)) * 100)}
              onChange={(e) => {
                const pct = Math.max(20, Math.min(95, Number(e.target.value) || 50)) / 100;
                const margin = (1 - pct) / 2;
                saveConfig({
                  ...cfg,
                  roi: [
                    Number(margin.toFixed(2)),
                    Number(margin.toFixed(2)),
                    Number((1 - margin).toFixed(2)),
                    Number((1 - margin).toFixed(2)),
                  ],
                });
              }}
              className="h-7 w-14 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-1.5 text-right font-mono tabular-nums text-[#ededed]"
            />
            %
          </label>
          <label className="flex items-center gap-1.5 text-[#85858b]">
            Min area
            <input
              type="number"
              min={1}
              max={40}
              step={0.5}
              value={cfg.min_area_pct}
              onChange={(e) => {
                const val = parseFloat(e.target.value);
                if (!Number.isNaN(val)) {
                  saveConfig({ ...cfg, min_area_pct: Math.max(0.5, Math.min(50, val)) });
                }
              }}
              className="h-7 w-14 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-1.5 text-right font-mono tabular-nums text-[#ededed]"
            />
            %
          </label>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-[#e5484d]/30 bg-[#e5484d]/10 px-3 py-2 text-xs text-[#e5484d]">
          {error}
        </div>
      )}
    </div>
  );
}
