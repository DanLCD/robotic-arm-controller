import { useEffect, useRef, useState } from 'react';
import { Pipette, RefreshCw, RotateCcw, VideoOff, X } from 'lucide-react';
import type { AutomationConfig, AutomationState, BottleColor } from '../types/automation';
import { ArmSlider, InlineNumericValue } from './ArmSlider';
import { MjpegImage } from './MjpegImage';

const API_BASE = import.meta.env.VITE_API_BASE ?? '';

const COLORS: { key: BottleColor; label: string; dot: string }[] = [
  { key: 'red', label: 'Red', dot: '#e5484d' },
  { key: 'blue', label: 'Blue', dot: '#4f9cf9' },
  { key: 'yellow', label: 'Yellow', dot: '#e5a93c' },
];

const FALLBACK_HSV: Record<BottleColor, number[][][]> = {
  red: [
    [
      [0, 110, 60],
      [10, 255, 255],
    ],
    [
      [170, 110, 60],
      [179, 255, 255],
    ],
  ],
  yellow: [
    [
      [20, 110, 80],
      [36, 255, 255],
    ],
  ],
  blue: [
    [
      [98, 110, 60],
      [132, 255, 255],
    ],
  ],
};

interface ColorCalibrationModalProps {
  open: boolean;
  cameraAvailable: boolean;
  connected: boolean;
  onClose: () => void;
  onSaved: () => void;
}

export function ColorCalibrationModal({
  open,
  cameraAvailable,
  connected,
  onClose,
  onSaved,
}: ColorCalibrationModalProps) {
  const [config, setConfig] = useState<AutomationConfig | null>(null);
  const [activeColor, setActiveColor] = useState<BottleColor>('red');
  const [viewMode, setViewMode] = useState<'overlay' | 'mask'>('overlay');
  const [reloadNonce, setReloadNonce] = useState<number>(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const maskParam = viewMode === 'mask' ? activeColor : '';
  const desiredPreviewUrl =
    open && cameraAvailable
      ? `${API_BASE}/api/camera/stream?annotated=1${maskParam ? `&mask_color=${maskParam}` : ''}`
      : null;
  const [previewUrl, setPreviewUrl] = useState<string | null>(desiredPreviewUrl);
  const wasOpenRef = useRef(false);
  const switchTimerRef = useRef<number | null>(null);

  const bumpStream = () => {
    setReloadNonce((n) => n + 1);
  };

  useEffect(() => {
    if (!open) return;
    setError(null);
    let active = true;
    (async () => {
      try {
        const res = await fetch(`${API_BASE}/api/automation/state`);
        if (!active) return;
        if (!res.ok) {
          const body = await res.json().catch(() => ({ detail: res.statusText }));
          setError(String(body.detail ?? `Failed to load calibration (${res.status})`));
          return;
        }
        const data: AutomationState = await res.json();
        if (active) {
          setConfig({
            ...data.config,
            hsv_ranges: data.config.hsv_ranges ?? FALLBACK_HSV,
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

  // Set preview URL immediately on initial open (no double-bump); debounce subsequent mode/color toggles
  useEffect(() => {
    if (switchTimerRef.current !== null) {
      window.clearTimeout(switchTimerRef.current);
      switchTimerRef.current = null;
    }

    if (!open) {
      wasOpenRef.current = false;
      setPreviewUrl(null);
      return;
    }

    if (!wasOpenRef.current) {
      wasOpenRef.current = true;
      setPreviewUrl(desiredPreviewUrl);
      return;
    }

    switchTimerRef.current = window.setTimeout(() => {
      switchTimerRef.current = null;
      setPreviewUrl(desiredPreviewUrl);
    }, 120);

    return () => {
      if (switchTimerRef.current !== null) {
        window.clearTimeout(switchTimerRef.current);
        switchTimerRef.current = null;
      }
    };
  }, [open, desiredPreviewUrl]);

  if (!open) return null;

  const hsvMap = config?.hsv_ranges ?? FALLBACK_HSV;
  const activeRanges = hsvMap[activeColor] ?? FALLBACK_HSV[activeColor];

  const updateHsvValue = (
    rangeIdx: number,
    boundIdx: 0 | 1,
    channelIdx: 0 | 1 | 2,
    val: number
  ) => {
    setConfig((prev) => {
      if (!prev) return prev;
      const currentMap = prev.hsv_ranges ?? FALLBACK_HSV;
      const nextRanges = (currentMap[activeColor] ?? []).map((rng, rIdx) => {
        if (rIdx !== rangeIdx) return rng;
        const nextRng = [
          [...rng[0]],
          [...rng[1]],
        ];
        nextRng[boundIdx][channelIdx] = val;
        // Keep min <= max
        if (boundIdx === 0 && nextRng[0][channelIdx] > nextRng[1][channelIdx]) {
          nextRng[1][channelIdx] = val;
        } else if (boundIdx === 1 && nextRng[1][channelIdx] < nextRng[0][channelIdx]) {
          nextRng[0][channelIdx] = val;
        }
        return nextRng;
      });
      return {
        ...prev,
        hsv_ranges: {
          ...currentMap,
          [activeColor]: nextRanges,
        },
      };
    });
  };

  const updateRoiSize = (axis: 'width' | 'height', pctRaw: number) => {
    if (!Number.isFinite(pctRaw)) return;
    const size = Math.max(8, Math.min(100, pctRaw)) / 100;
    setConfig((prev) => {
      if (!prev) return prev;
      const roi = [...prev.roi];
      if (axis === 'width') {
        const center = ((roi[0] ?? 0.25) + (roi[2] ?? 0.75)) / 2;
        let x1 = center - size / 2;
        let x2 = center + size / 2;
        if (x1 < 0) {
          x2 = Math.min(1, x2 - x1);
          x1 = 0;
        } else if (x2 > 1) {
          x1 = Math.max(0, x1 - (x2 - 1));
          x2 = 1;
        }
        roi[0] = Math.round(x1 * 1000) / 1000;
        roi[2] = Math.round(x2 * 1000) / 1000;
      } else {
        const center = ((roi[1] ?? 0.2) + (roi[3] ?? 0.8)) / 2;
        let y1 = center - size / 2;
        let y2 = center + size / 2;
        if (y1 < 0) {
          y2 = Math.min(1, y2 - y1);
          y1 = 0;
        } else if (y2 > 1) {
          y1 = Math.max(0, y1 - (y2 - 1));
          y2 = 1;
        }
        roi[1] = Math.round(y1 * 1000) / 1000;
        roi[3] = Math.round(y2 * 1000) / 1000;
      }
      return { ...prev, roi };
    });
  };

  const pushConfig = async (closeAfter: boolean) => {
    if (!config || busy) return;
    setBusy(true);
    setError(null);
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 8000);
    try {
      const res = await fetch(`${API_BASE}/api/automation/config`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify(config),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({ detail: res.statusText }));
        setError(String(body.detail ?? `Save failed (${res.status})`));
        return;
      }
      const data: AutomationState = await res.json();
      setConfig(data.config);
      onSaved();
      if (closeAfter) {
        onClose();
      }
    } catch (err) {
      setError(
        err instanceof DOMException && err.name === 'AbortError'
          ? 'Save timed out — check backend connection'
          : String(err)
      );
    } finally {
      window.clearTimeout(timeoutId);
      setBusy(false);
    }
  };

  const handleSample = async () => {
    if (busy) return;
    setBusy(true);
    setError(null);
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 8000);
    try {
      const res = await fetch(`${API_BASE}/api/automation/calibrate-color/${activeColor}`, {
        method: 'POST',
        signal: controller.signal,
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({ detail: res.statusText }));
        setError(String(body.detail ?? 'Sampling failed'));
        return;
      }
      const data = await res.json();
      const sampledRanges = data.state?.config?.hsv_ranges?.[activeColor];
      if (sampledRanges) {
        setConfig((prev) => {
          if (!prev) return data.state.config as AutomationConfig;
          return {
            ...prev,
            hsv_ranges: {
              ...(prev.hsv_ranges ?? FALLBACK_HSV),
              [activeColor]: sampledRanges,
            },
          };
        });
      }
      onSaved();
    } catch (err) {
      setError(
        err instanceof DOMException && err.name === 'AbortError'
          ? 'Sampling timed out — check camera feed'
          : String(err)
      );
    } finally {
      window.clearTimeout(timeoutId);
      setBusy(false);
    }
  };

  const handleResetDefaults = async () => {
    if (busy) return;
    setBusy(true);
    setError(null);
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 8000);
    try {
      const res = await fetch(`${API_BASE}/api/automation/reset-colors`, {
        method: 'POST',
        signal: controller.signal,
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({ detail: res.statusText }));
        setError(String(body.detail ?? `Reset failed (${res.status})`));
        return;
      }
      const data: AutomationState = await res.json();
      setConfig(data.config);
      onSaved();
    } catch (err) {
      setError(
        err instanceof DOMException && err.name === 'AbortError'
          ? 'Reset timed out — check backend connection'
          : String(err)
      );
    } finally {
      window.clearTimeout(timeoutId);
      setBusy(false);
    }
  };

  const roiWidthPct = Math.round(((config?.roi[2] ?? 0.75) - (config?.roi[0] ?? 0.25)) * 100);
  const roiHeightPct = Math.round(((config?.roi[3] ?? 0.8) - (config?.roi[1] ?? 0.2)) * 100);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="color-calibration-title"
        className="flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-[rgba(237,237,237,0.12)] bg-[#19191b] shadow-[0_20px_48px_rgba(0,0,0,0.6)]"
      >
        {/* Header */}
        <div className="flex h-12 shrink-0 items-center justify-between border-b border-[rgba(237,237,237,0.08)] bg-[#141415] px-4">
          <h2 id="color-calibration-title" className="text-sm font-medium text-[#ededed]">
            Color calibration
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close color calibration"
            className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#85858b] transition-colors duration-150 hover:bg-[#232325] hover:text-[#ededed]"
          >
            <X size={16} strokeWidth={1.5} />
          </button>
        </div>

        {/* Two-Column Body */}
        <div className="grid flex-1 min-h-0 grid-cols-1 gap-4 overflow-y-auto p-4 lg:grid-cols-12">
          {/* Left: Live Camera Preview (Overlay / HSV Mask) */}
          <div className="flex flex-col gap-2 lg:col-span-7">
            <div className="flex items-center justify-between">
              <div className="flex h-8 items-center rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-1">
                <button
                  type="button"
                  onClick={() => setViewMode('overlay')}
                  className={`h-6 rounded-[5px] px-3 text-xs font-medium transition-colors duration-150 ${
                    viewMode === 'overlay'
                      ? 'bg-[#232325] text-[#ededed] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                      : 'text-[#85858b] hover:text-[#ededed]'
                  }`}
                >
                  Detection overlay
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode('mask')}
                  className={`h-6 rounded-[5px] px-3 text-xs font-medium transition-colors duration-150 ${
                    viewMode === 'mask'
                      ? 'bg-[#232325] text-[#e5a93c] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                      : 'text-[#85858b] hover:text-[#ededed]'
                  }`}
                >
                  HSV mask
                </button>
              </div>

              {cameraAvailable && (
                <button
                  type="button"
                  onClick={bumpStream}
                  title="Reconnect preview"
                  className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] px-2.5 text-xs text-[#a1a1a6] hover:text-[#ededed]"
                >
                  <RefreshCw size={14} strokeWidth={1.5} />
                  Refresh
                </button>
              )}
            </div>

            <div className="flex flex-1 min-h-[280px] items-center justify-center overflow-hidden rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#0f0f10] p-2">
              {cameraAvailable && previewUrl ? (
                <MjpegImage
                  src={previewUrl}
                  reloadKey={reloadNonce}
                  alt="Color calibration live preview"
                  className="h-full max-h-[420px] w-full rounded object-contain"
                />
              ) : (
                <div className="flex flex-col items-center justify-center text-center p-6">
                  <VideoOff size={20} strokeWidth={1.5} className="mb-2 text-[#85858b]" />
                  <p className="text-xs font-medium text-[#a1a1a6]">Camera offline</p>
                  <p className="mt-1 text-xs text-[#85858b]">
                    Connect the Raspberry Pi camera to preview and sample bottle colors
                  </p>
                </div>
              )}
            </div>

            <p className="text-xs text-[#85858b]">
              Center a bottle inside the inner guide box and click Sample from ROI, or switch to HSV
              mask and fine-tune sliders below.
            </p>
          </div>

          {/* Right: Color Tabs, 1-Click Sample, HSV Sliders & ROI */}
          <div className="flex flex-col gap-3 lg:col-span-5">
            {/* Color Selector Tabs */}
            <div className="grid grid-cols-3 gap-1 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-1">
              {COLORS.map((c) => (
                <button
                  key={c.key}
                  type="button"
                  onClick={() => setActiveColor(c.key)}
                  className={`inline-flex h-7 items-center justify-center gap-1.5 rounded-[5px] text-xs font-medium transition-colors duration-150 ${
                    activeColor === c.key
                      ? 'bg-[#232325] text-[#ededed] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                      : 'text-[#85858b] hover:text-[#ededed]'
                  }`}
                >
                  <span className="h-2 w-2 rounded-full" style={{ backgroundColor: c.dot }} />
                  {c.label}
                </button>
              ))}
            </div>

            {/* 1-Click Sample Button */}
            <button
              type="button"
              disabled={!connected || !cameraAvailable || busy}
              onClick={handleSample}
              className="inline-flex h-9 w-full items-center justify-center gap-2 rounded-lg border border-[rgba(237,237,237,0.14)] bg-[#232325] px-3 text-xs font-medium text-[#ededed] transition-colors duration-150 hover:bg-[#2c2c30] disabled:opacity-40"
            >
              <Pipette size={15} strokeWidth={1.5} className="text-[#e5a93c]" />
              Sample {activeColor} bottle from ROI
            </button>

            {/* HSV Range Sliders */}
            <div className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3 space-y-3">
              {activeRanges.map((rng, rIdx) => (
                <div
                  key={rIdx}
                  className={rIdx > 0 ? 'border-t border-[rgba(237,237,237,0.06)] pt-3 space-y-2' : 'space-y-2'}
                >
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-medium text-[#a1a1a6]">
                      HSV range {activeRanges.length > 1 ? `#${rIdx + 1}` : ''}
                    </span>
                    <span className="font-mono text-[#85858b] tabular-nums">
                      H {rng[0][0]}–{rng[1][0]} · S {rng[0][1]}–{rng[1][1]} · V {rng[0][2]}–{rng[1][2]}
                    </span>
                  </div>

                  {(
                    [
                      { label: 'Hue', idx: 0 as const, max: 179 },
                      { label: 'Sat', idx: 1 as const, max: 255 },
                      { label: 'Val', idx: 2 as const, max: 255 },
                    ]
                  ).map((ch) => (
                    <div key={ch.label} className="grid grid-cols-[32px_28px_1fr_1fr_28px] items-center gap-1.5 text-xs">
                      <span className="font-mono text-[#85858b]">{ch.label}</span>
                      <InlineNumericValue
                        value={rng[0][ch.idx]}
                        min={0}
                        max={ch.max}
                        step={1}
                        decimals={0}
                        ariaLabel={`${ch.label} min`}
                        className="text-[11px] text-[#a1a1a6]"
                        onCommit={(v) => updateHsvValue(rIdx, 0, ch.idx, v)}
                      />
                      <ArmSlider
                        size="compact"
                        min={0}
                        max={ch.max}
                        step={1}
                        value={rng[0][ch.idx]}
                        ariaLabel={`${ch.label} min`}
                        onChange={(v) => updateHsvValue(rIdx, 0, ch.idx, v)}
                      />
                      <ArmSlider
                        size="compact"
                        min={0}
                        max={ch.max}
                        step={1}
                        value={rng[1][ch.idx]}
                        ariaLabel={`${ch.label} max`}
                        onChange={(v) => updateHsvValue(rIdx, 1, ch.idx, v)}
                      />
                      <InlineNumericValue
                        value={rng[1][ch.idx]}
                        min={0}
                        max={ch.max}
                        step={1}
                        decimals={0}
                        ariaLabel={`${ch.label} max`}
                        className="text-[11px] text-[#a1a1a6]"
                        onCommit={(v) => updateHsvValue(rIdx, 1, ch.idx, v)}
                      />
                    </div>
                  ))}
                </div>
              ))}
            </div>

            {/* ROI & Debounce Settings */}
            {config && (
              <div className="rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-3 space-y-2">
                <div className="text-xs font-medium text-[#a1a1a6]">Detection region & debounce</div>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <label className="flex items-center justify-between gap-1 text-[#85858b]">
                    ROI W %
                    <input
                      type="number"
                      min={8}
                      max={100}
                      step={1}
                      value={roiWidthPct}
                      onChange={(e) => updateRoiSize('width', Number(e.target.value))}
                      className="h-7 w-16 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-right font-mono tabular-nums text-[#ededed]"
                    />
                  </label>
                  <label className="flex items-center justify-between gap-1 text-[#85858b]">
                    ROI H %
                    <input
                      type="number"
                      min={8}
                      max={100}
                      step={1}
                      value={roiHeightPct}
                      onChange={(e) => updateRoiSize('height', Number(e.target.value))}
                      className="h-7 w-16 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-right font-mono tabular-nums text-[#ededed]"
                    />
                  </label>
                  <label className="flex items-center justify-between gap-1 text-[#85858b]">
                    Min area %
                    <input
                      type="number"
                      min={0.5}
                      max={50}
                      step={0.5}
                      value={config.min_area_pct}
                      onChange={(e) => {
                        const v = parseFloat(e.target.value);
                        if (!Number.isNaN(v)) {
                          setConfig({ ...config, min_area_pct: Math.max(0.5, Math.min(50, v)) });
                        }
                      }}
                      className="h-7 w-16 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-right font-mono tabular-nums text-[#ededed]"
                    />
                  </label>
                  <label className="flex items-center justify-between gap-1 text-[#85858b]">
                    Confirm
                    <input
                      type="number"
                      min={1}
                      max={20}
                      step={1}
                      value={config.confirm_frames}
                      onChange={(e) => {
                        const v = parseInt(e.target.value, 10);
                        if (!Number.isNaN(v)) {
                          setConfig({ ...config, confirm_frames: Math.max(1, Math.min(20, v)) });
                        }
                      }}
                      title="Consecutive frames needed to confirm a bottle"
                      className="h-7 w-16 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-right font-mono tabular-nums text-[#ededed]"
                    />
                  </label>
                  <label className="col-span-2 flex items-center justify-between gap-1 text-[#85858b]">
                    Release frames (same-color re-arm)
                    <input
                      type="number"
                      min={1}
                      max={20}
                      step={1}
                      value={config.release_frames ?? 2}
                      onChange={(e) => {
                        const v = parseInt(e.target.value, 10);
                        if (!Number.isNaN(v)) {
                          setConfig({ ...config, release_frames: Math.max(1, Math.min(20, v)) });
                        }
                      }}
                      title="Empty frames before the same color can trigger again"
                      className="h-7 w-16 rounded border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-2 text-right font-mono tabular-nums text-[#ededed]"
                    />
                  </label>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Always-Visible Error Banner */}
        {error && (
          <div className="shrink-0 border-t border-[#e5484d]/30 bg-[#e5484d]/10 px-4 py-2 text-xs text-[#e5484d]">
            {error}
          </div>
        )}

        {/* Footer */}
        <div className="flex h-14 shrink-0 items-center justify-between border-t border-[rgba(237,237,237,0.08)] bg-[#141415] px-4">
          <button
            type="button"
            disabled={busy}
            onClick={handleResetDefaults}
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
              Close
            </button>
            <button
              type="button"
              disabled={!config || busy}
              onClick={() => void pushConfig(false)}
              className="h-8 rounded-lg border border-[rgba(237,237,237,0.16)] bg-[#232325] px-3 text-xs font-medium text-[#ededed] transition-colors duration-150 hover:bg-[#2c2c30] disabled:opacity-40"
            >
              Apply live
            </button>
            <button
              type="button"
              disabled={!config || busy}
              onClick={() => void pushConfig(true)}
              className="h-8 rounded-lg bg-[#e5a93c] px-4 text-xs font-medium text-[#141415] transition-colors duration-150 hover:bg-[#edb854] disabled:opacity-40"
            >
              {busy ? 'Saving...' : 'Save & close'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
