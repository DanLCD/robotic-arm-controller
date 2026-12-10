import { useEffect, useRef, useState } from 'react';

interface ArmSliderProps {
  min: number;
  max: number;
  step?: number;
  value: number;
  disabled?: boolean;
  onChange: (value: number) => void;
  onCommit?: (value: number) => void;
  markerValue?: number;
  markerTitle?: string;
  size?: 'default' | 'compact';
  ariaLabel?: string;
  className?: string;
}

function clampAndSnap(raw: number, min: number, max: number, step: number): number {
  const clamped = Math.max(min, Math.min(max, raw));
  if (step <= 0) return clamped;
  const snapped = Math.round((clamped - min) / step) * step + min;
  const decimals = (String(step).split('.')[1] ?? '').length;
  const fixed = Number(snapped.toFixed(decimals));
  return Math.max(min, Math.min(max, fixed));
}

export function ArmSlider({
  min,
  max,
  step = 1,
  value,
  disabled = false,
  onChange,
  onCommit,
  markerValue,
  markerTitle,
  size = 'default',
  ariaLabel,
  className = '',
}: ArmSliderProps) {
  const trackRef = useRef<HTMLDivElement | null>(null);
  const draggingRef = useRef(false);
  const latestValRef = useRef(value);
  const [isDragging, setIsDragging] = useState(false);

  latestValRef.current = value;

  useEffect(() => {
    if (disabled && draggingRef.current) {
      draggingRef.current = false;
      setIsDragging(false);
    }
  }, [disabled]);

  const range = max - min;
  const clampedVal = Math.max(min, Math.min(max, value));
  const pct = range > 0 ? ((clampedVal - min) / range) * 100 : 0;
  const markerPct =
    markerValue !== undefined && range > 0
      ? Math.max(0, Math.min(100, ((markerValue - min) / range) * 100))
      : null;

  const valueFromClientX = (clientX: number): number => {
    const el = trackRef.current;
    if (!el || range <= 0) return min;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0) return min;
    const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    return clampAndSnap(min + ratio * range, min, max, step);
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (disabled || e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    draggingRef.current = true;
    setIsDragging(true);
    const next = valueFromClientX(e.clientX);
    latestValRef.current = next;
    onChange(next);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!draggingRef.current || disabled) return;
    const next = valueFromClientX(e.clientX);
    if (next !== latestValRef.current) {
      latestValRef.current = next;
      onChange(next);
    }
  };

  const finishDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!draggingRef.current) return;
    draggingRef.current = false;
    setIsDragging(false);
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    if (!disabled) {
      onCommit?.(latestValRef.current);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (disabled) return;
    let next: number | null = null;
    if (e.key === 'ArrowRight' || e.key === 'ArrowUp') {
      next = clampAndSnap(value + step, min, max, step);
    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') {
      next = clampAndSnap(value - step, min, max, step);
    } else if (e.key === 'PageUp') {
      next = clampAndSnap(value + step * 10, min, max, step);
    } else if (e.key === 'PageDown') {
      next = clampAndSnap(value - step * 10, min, max, step);
    } else if (e.key === 'Home') {
      next = min;
    } else if (e.key === 'End') {
      next = max;
    }
    if (next !== null) {
      e.preventDefault();
      latestValRef.current = next;
      onChange(next);
      onCommit?.(next);
    }
  };

  const isCompact = size === 'compact';
  const hitHeightClass = isCompact ? 'h-[22px]' : 'h-[26px]';
  const trackHeightClass = 'h-1';
  const thumbSizeClass = isCompact ? 'h-3.5 w-3.5' : 'h-[18px] w-[18px]';
  const markerHeightClass = isCompact ? 'h-3.5' : 'h-[18px]';

  return (
    <div
      role="slider"
      tabIndex={disabled ? -1 : 0}
      aria-label={ariaLabel}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuenow={clampedVal}
      aria-disabled={disabled}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={finishDrag}
      onPointerCancel={finishDrag}
      onKeyDown={handleKeyDown}
      className={`group relative flex w-full touch-none select-none items-center ${hitHeightClass} ${
        disabled ? 'cursor-not-allowed opacity-45' : 'cursor-ew-resize'
      } ${className}`}
    >
      {/* Full-width track bar */}
      <div
        ref={trackRef}
        className={`relative w-full rounded-full transition-colors duration-150 ${trackHeightClass} ${
          disabled
            ? 'bg-[#242428]'
            : isDragging
              ? 'bg-[#2c2c30]'
              : 'bg-[#242428] group-hover:bg-[#2c2c30]'
        }`}
      >
        {/* Active left-side fill */}
        <div
          style={{ width: `${pct}%` }}
          className={`absolute inset-y-0 left-0 rounded-full transition-colors duration-150 ${
            disabled
              ? 'bg-[#525258]'
              : isDragging
                ? 'bg-[#e5a93c]'
                : 'bg-[#b5852f] group-hover:bg-[#e5a93c]'
          }`}
        />

        {/* Optional home-position tick mark */}
        {markerPct !== null && (
          <span
            aria-hidden="true"
            title={markerTitle}
            style={{ left: `${markerPct}%` }}
            className={`pointer-events-none absolute top-1/2 w-px -translate-y-1/2 bg-[rgba(237,237,237,0.32)] ${markerHeightClass}`}
          />
        )}

        {/* Solid circular thumb — toned down at rest, pure white on hover/drag */}
        <div
          style={{ left: `${pct}%` }}
          className={`pointer-events-none absolute top-1/2 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-[#141415] shadow-[0_1px_3px_rgba(0,0,0,0.45)] transition-[background-color,transform] duration-150 ${thumbSizeClass} ${
            disabled
              ? 'bg-[#85858b]'
              : isDragging
                ? 'scale-105 bg-white'
                : 'bg-[#c8c8ce] group-hover:scale-105 group-hover:bg-white'
          }`}
        />
      </div>
    </div>
  );
}

interface InlineNumericValueProps {
  value: number;
  min: number;
  max: number;
  step?: number;
  decimals?: number;
  unit?: string;
  unitGap?: boolean;
  disabled?: boolean;
  ariaLabel?: string;
  className?: string;
  onCommit: (value: number) => void;
}

export function InlineNumericValue({
  value,
  min,
  max,
  step = 1,
  decimals = 0,
  unit = '',
  unitGap = false,
  disabled = false,
  ariaLabel,
  className = '',
  onCommit,
}: InlineNumericValueProps) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const inputRef = useRef<HTMLInputElement | null>(null);
  const finishedRef = useRef(false);

  useEffect(() => {
    if (editing && inputRef.current) {
      inputRef.current.focus();
      inputRef.current.select();
    }
  }, [editing]);

  const formatted = value.toFixed(decimals);

  const startEditing = () => {
    if (disabled) return;
    finishedRef.current = false;
    setDraft(formatted);
    setEditing(true);
  };

  const commit = () => {
    if (finishedRef.current) return;
    finishedRef.current = true;
    setEditing(false);
    const parsed = parseFloat(draft);
    if (Number.isNaN(parsed)) return;
    const next = clampAndSnap(parsed, min, max, step);
    onCommit(next);
  };

  const cancel = () => {
    if (finishedRef.current) return;
    finishedRef.current = true;
    setEditing(false);
  };

  if (editing) {
    return (
      <span className={`inline-flex items-baseline justify-end font-mono tabular-nums ${className}`}>
        <input
          ref={inputRef}
          type="text"
          inputMode="decimal"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              commit();
            } else if (e.key === 'Escape') {
              e.preventDefault();
              cancel();
            }
          }}
          aria-label={ariaLabel}
          style={{ width: `${Math.max(3, draft.length + 1)}ch` }}
          className="rounded bg-[#232325] px-1 text-right font-mono tabular-nums text-white ring-1 ring-[#e5a93c]/80 focus:outline-none focus:ring-2 focus:ring-[#e5a93c]"
        />
        {unit && (
          <span className={unitGap ? 'ml-1 text-[#a1a1a6]' : 'text-[#a1a1a6]'}>{unit}</span>
        )}
      </span>
    );
  }

  return (
    <span
      role="button"
      tabIndex={disabled ? -1 : 0}
      onClick={startEditing}
      onKeyDown={(e) => {
        if (!disabled && (e.key === 'Enter' || e.key === ' ')) {
          e.preventDefault();
          startEditing();
        }
      }}
      title={disabled ? undefined : 'Click to enter value manually'}
      aria-label={ariaLabel ? `${ariaLabel}: ${formatted}${unitGap ? ' ' : ''}${unit}` : undefined}
      className={`inline-flex items-baseline justify-end rounded px-1 -mx-1 font-mono tabular-nums transition-colors duration-100 ${
        disabled
          ? 'cursor-default'
          : 'cursor-text hover:bg-[rgba(237,237,237,0.08)] hover:text-white'
      } ${className}`}
    >
      <span>{formatted}</span>
      {unit && <span className={unitGap ? 'ml-1' : ''}>{unit}</span>}
    </span>
  );
}
