import { DEFAULT_JOINTS, type ArmState, type JointConfig } from '../types/arm';
import { ArmSlider, InlineNumericValue } from './ArmSlider';

interface JointControlsProps {
  joints?: JointConfig[];
  angles: number[];
  liveAngles: number[];
  speedDps: number;
  state: ArmState;
  connected: boolean;
  spatialMode?: boolean;
  onAngleChange: (index: number, value: number) => void;
  onAngleCommit?: (index: number, value: number) => void;
  onSpeedChange: (speed: number) => void;
}

export function JointControls({
  joints = DEFAULT_JOINTS,
  angles,
  liveAngles,
  speedDps,
  state,
  connected,
  spatialMode = false,
  onAngleChange,
  onAngleCommit,
  onSpeedChange,
}: JointControlsProps) {
  const locked = !connected || state === 'ESTOPPED' || state === 'DISCONNECTED';

  return (
    <div className="flex h-full flex-col rounded-xl border border-[rgba(237,237,237,0.08)] bg-[#19191b] p-3">
      {/* Header */}
      <div className="mb-2 flex shrink-0 items-center justify-between">
        <h2 className="text-sm font-medium text-[#ededed]">Joint controls</h2>
        {locked ? (
          <span className="rounded bg-[#e5484d]/15 px-2 py-0.5 text-xs font-medium text-[#e5484d]">
            {state === 'ESTOPPED' ? 'E-stopped' : 'Offline'}
          </span>
        ) : spatialMode ? (
          <span className="rounded border border-[rgba(237,237,237,0.08)] bg-[#232325] px-2 py-0.5 text-xs font-medium text-[#e5a93c]">
            Spatial IK
          </span>
        ) : (
          <span className="font-mono text-xs text-[#85858b]">6 axes</span>
        )}
      </div>

      {/* Motion Speed Control */}
      <div className="mb-3 shrink-0 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] px-3 py-2">
        <div className="mb-0.5 flex items-center justify-between text-xs">
          <span className="text-[#a1a1a6]">Motion speed</span>
          <InlineNumericValue
            value={speedDps}
            min={5}
            max={180}
            step={1}
            decimals={0}
            unit="°/s"
            unitGap
            disabled={locked}
            ariaLabel="Motion speed"
            className="text-[#ededed]"
            onCommit={onSpeedChange}
          />
        </div>
        <ArmSlider
          min={5}
          max={180}
          step={1}
          value={speedDps}
          disabled={locked}
          ariaLabel="Motion speed (5 to 180 degrees per second)"
          onChange={onSpeedChange}
        />
      </div>

      {/* Column Legend */}
      <div className="mb-1 flex shrink-0 items-center justify-between px-0.5 text-xs text-[#85858b]">
        <span>Axis</span>
        <div className="flex items-center gap-3 font-mono">
          <span className="w-14 text-right">Live</span>
          <span className="w-14 text-right">Target</span>
        </div>
      </div>

      {/* 6 Joint Rows distributed cleanly to fit without scrolling */}
      <div className="flex flex-1 min-h-0 flex-col justify-between gap-1">
        {joints.map((joint, idx) => {
          const targetVal = angles[idx] ?? joint.home_angle;
          const liveVal = liveAngles[idx] ?? joint.home_angle;

          return (
            <div
              key={joint.id}
              className="flex flex-col justify-center border-t border-[rgba(237,237,237,0.06)] pt-2 first:border-t-0 first:pt-0"
            >
              <div className="mb-0.5 flex items-center justify-between text-xs">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="inline-flex h-5 w-7 shrink-0 items-center justify-center rounded-[4px] border border-[rgba(237,237,237,0.08)] bg-[#232325] font-mono text-xs text-[#a1a1a6]">
                    J{joint.id}
                  </span>
                  <span className="truncate font-medium text-[#ededed]">
                    {joint.name}
                  </span>
                </div>

                <div className="flex shrink-0 items-center gap-3 font-mono tabular-nums">
                  <span className="w-14 text-right text-[#a1a1a6]">
                    {liveVal.toFixed(1)}°
                  </span>
                  <div className="flex w-14 justify-end">
                    <InlineNumericValue
                      value={targetVal}
                      min={joint.min_angle}
                      max={joint.max_angle}
                      step={0.5}
                      decimals={1}
                      unit="°"
                      disabled={locked}
                      ariaLabel={`${joint.name} target angle`}
                      className="text-[#ededed]"
                      onCommit={(v) => (onAngleCommit ?? onAngleChange)(idx, v)}
                    />
                  </div>
                </div>
              </div>

              {/* Touchpad-friendly full-bar slider with home-position tick mark */}
              <ArmSlider
                min={joint.min_angle}
                max={joint.max_angle}
                step={1}
                value={targetVal}
                markerValue={joint.home_angle}
                markerTitle={`Home: ${joint.home_angle}°`}
                disabled={locked}
                ariaLabel={`${joint.name} angle (${joint.min_angle}° to ${joint.max_angle}°)`}
                onChange={(v) => onAngleChange(idx, v)}
                onCommit={(v) => onAngleCommit?.(idx, v)}
              />
            </div>
          );
        })}
      </div>
    </div>
  );
}
