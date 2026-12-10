import { useCallback, useEffect, useRef, useState } from 'react';
import { Arm3DViewport, type ControlMode } from './components/Arm3DViewport';
import { AutomationPanel } from './components/AutomationPanel';
import { CameraPanel, EmbeddedCameraView } from './components/CameraPanel';
import { ColorCalibrationModal } from './components/ColorCalibrationModal';
import { JointControls } from './components/JointControls';
import { SettingsModal } from './components/SettingsModal';
import { TopBar } from './components/TopBar';
import { useArmSocket } from './hooks/useArmSocket';
import type { IKSolution } from './kinematics/ikSolver';
import { DEFAULT_JOINTS, type JointConfig } from './types/arm';
import type { AutomationMode } from './types/automation';

const API_BASE = import.meta.env.VITE_API_BASE ?? '';
const INITIAL_ANGLES = DEFAULT_JOINTS.map((j) => j.home_angle);
const SPATIAL_SEND_THROTTLE_MS = 80; // ~12 Hz max while dragging
const JOINT_SEND_THROTTLE_MS = 60; // ~16 Hz max while dragging sliders

export function App() {
  const {
    connected,
    telemetry,
    lastLog,
    ports,
    refreshPorts,
    sendJoints,
    sendHome,
    sendEstop,
    sendReset,
    switchDriver,
  } = useArmSocket();

  const [joints, setJoints] = useState<JointConfig[]>(DEFAULT_JOINTS);
  const [targetAngles, setTargetAngles] = useState<number[]>(INITIAL_ANGLES);
  const [speedDps, setSpeedDps] = useState<number>(45);
  const [controlMode, setControlMode] = useState<ControlMode>('joint');
  const [sidebarTab, setSidebarTab] = useState<'joints' | 'automation'>('joints');
  const [automationMode, setAutomationMode] = useState<AutomationMode>('sorting');
  const [liveSync, setLiveSync] = useState<boolean>(true);
  const [cameraOpen, setCameraOpen] = useState<boolean>(false);
  const [settingsOpen, setSettingsOpen] = useState<boolean>(false);
  const [colorModalOpen, setColorModalOpen] = useState<boolean>(false);
  const [settingsVersion, setSettingsVersion] = useState<number>(0);
  const lastSpatialSendRef = useRef<number>(0);
  const hasSyncedRef = useRef<boolean>(false);
  const targetAnglesRef = useRef<number[]>(INITIAL_ANGLES);
  const lastJointSendRef = useRef<number>(0);
  const jointThrottleTimerRef = useRef<number | null>(null);
  const speedDpsRef = useRef<number>(speedDps);
  speedDpsRef.current = speedDps;

  const updateTargetAngles = useCallback((next: number[] | ((prev: number[]) => number[])) => {
    setTargetAngles((prev) => {
      const resolved = typeof next === 'function' ? next(prev) : next;
      targetAnglesRef.current = resolved;
      return resolved;
    });
  }, []);

  const clearJointThrottle = useCallback(() => {
    if (jointThrottleTimerRef.current !== null) {
      window.clearTimeout(jointThrottleTimerRef.current);
      jointThrottleTimerRef.current = null;
    }
  }, []);

  useEffect(() => clearJointThrottle, [clearJointThrottle]);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const res = await fetch(`${API_BASE}/api/joints`);
        if (res.ok && active) {
          const data: JointConfig[] = await res.json();
          if (data.length === 6) {
            setJoints(data);
          }
        }
      } catch {
        // fallback to DEFAULT_JOINTS
      }
    })();
    return () => {
      active = false;
    };
  }, [connected]);

  const liveAngles = telemetry?.angles ?? INITIAL_ANGLES;
  const armState = telemetry?.state ?? 'DISCONNECTED';
  const driver = telemetry?.driver ?? 'mock';
  const locked = !connected || armState === 'ESTOPPED' || armState === 'DISCONNECTED';
  const cameraSessionKey = `${driver}:${telemetry?.port ?? ''}:${armState === 'DISCONNECTED' ? 'off' : 'on'}`;

  useEffect(() => {
    if (!connected) {
      hasSyncedRef.current = false;
      clearJointThrottle();
    }
  }, [connected, clearJointThrottle]);

  useEffect(() => {
    if (!telemetry) return;
    const synced = telemetry.targets ?? telemetry.angles;
    if (!synced) return;
    if (!hasSyncedRef.current) {
      hasSyncedRef.current = true;
      updateTargetAngles(synced);
      return;
    }
    if (telemetry.state === 'ESTOPPED' || sidebarTab !== 'joints') {
      updateTargetAngles(synced);
    }
  }, [telemetry, sidebarTab, updateTargetAngles]);

  const handleTabChange = (nextTab: 'joints' | 'automation') => {
    if (nextTab === 'joints' && telemetry) {
      updateTargetAngles(telemetry.targets ?? telemetry.angles);
    }
    setSidebarTab(nextTab);
  };

  const handleAngleChange = useCallback(
    (index: number, value: number) => {
      const next = [...targetAnglesRef.current];
      next[index] = value;
      targetAnglesRef.current = next;
      setTargetAngles(next);

      const now = performance.now();
      const elapsed = now - lastJointSendRef.current;
      if (elapsed >= JOINT_SEND_THROTTLE_MS) {
        clearJointThrottle();
        lastJointSendRef.current = now;
        sendJoints(next, speedDpsRef.current);
      } else if (jointThrottleTimerRef.current === null) {
        jointThrottleTimerRef.current = window.setTimeout(() => {
          jointThrottleTimerRef.current = null;
          lastJointSendRef.current = performance.now();
          sendJoints(targetAnglesRef.current, speedDpsRef.current);
        }, JOINT_SEND_THROTTLE_MS - elapsed);
      }
    },
    [clearJointThrottle, sendJoints]
  );

  const handleAngleCommit = useCallback(
    (index: number, value: number) => {
      clearJointThrottle();
      const next = [...targetAnglesRef.current];
      next[index] = value;
      targetAnglesRef.current = next;
      setTargetAngles(next);
      lastJointSendRef.current = performance.now();
      sendJoints(next, speedDpsRef.current);
    },
    [clearJointThrottle, sendJoints]
  );

  const handleSpeedChange = (speed: number) => {
    setSpeedDps(speed);
    speedDpsRef.current = speed;
    if (armState === 'MOVING') {
      sendJoints(targetAnglesRef.current, speed);
    }
  };

  const handleHome = () => {
    clearJointThrottle();
    updateTargetAngles(joints.map((j) => j.home_angle));
    sendHome();
  };

  const handleSpatialSolve = useCallback(
    (solution: IKSolution, isFinal: boolean) => {
      updateTargetAngles(solution.angles);
      if (!liveSync) return;

      const now = performance.now();
      if (isFinal || now - lastSpatialSendRef.current >= SPATIAL_SEND_THROTTLE_MS) {
        lastSpatialSendRef.current = now;
        sendJoints(solution.angles, speedDpsRef.current);
      }
    },
    [liveSync, sendJoints, updateTargetAngles]
  );

  const viewportAngles =
    controlMode === 'spatial' && !liveSync ? targetAngles : liveAngles;

  const viewportContainerClass =
    sidebarTab === 'joints'
      ? 'flex-1 min-h-0'
      : automationMode === 'arm_pick'
        ? 'min-h-0 w-full lg:w-[40%]'
        : 'hidden';

  return (
    <div className="flex min-h-screen flex-col bg-[#141415] text-[#ededed] lg:h-screen lg:overflow-hidden">
      <TopBar
        connected={connected}
        state={armState}
        driver={driver}
        activePort={telemetry?.port ?? null}
        auxConnected={telemetry?.aux_connected ?? null}
        ports={ports}
        controlMode={controlMode}
        cameraOpen={cameraOpen}
        cameraAvailable={telemetry?.camera_available ?? false}
        onControlModeChange={setControlMode}
        onToggleCamera={() => setCameraOpen((v) => !v)}
        onOpenSettings={() => setSettingsOpen(true)}
        onRefreshPorts={refreshPorts}
        onSwitchDriver={switchDriver}
        onHome={handleHome}
        onEstop={sendEstop}
        onReset={sendReset}
      />

      <main className="mx-auto flex w-full max-w-[1800px] flex-1 min-h-0 flex-col gap-3 p-4 lg:flex-row">
        {/* Main Stage: Full-Height 3D Viewport / Embedded Camera + Status Bar */}
        <section className="flex flex-1 min-h-0 flex-col gap-3">
          <div className="flex flex-1 min-h-0 flex-col gap-3 lg:flex-row">
            <div className={viewportContainerClass}>
              <Arm3DViewport
                joints={joints}
                angles={viewportAngles}
                state={armState}
                controlMode={controlMode}
                locked={locked}
                liveSync={liveSync}
                onLiveSyncChange={setLiveSync}
                onSendPose={() => sendJoints(targetAnglesRef.current, speedDps)}
                onSpatialSolve={handleSpatialSolve}
              />
            </div>
            {sidebarTab === 'automation' && (
              <div
                className={
                  automationMode === 'arm_pick'
                    ? 'min-h-0 w-full lg:w-[60%]'
                    : 'flex-1 min-h-0'
                }
              >
                <EmbeddedCameraView
                  available={!colorModalOpen && !settingsOpen && (telemetry?.camera_available ?? false)}
                  streamUrl={!colorModalOpen && !settingsOpen && telemetry?.camera_available ? '/api/camera/stream' : null}
                  sessionKey={cameraSessionKey}
                />
              </div>
            )}
          </div>

          {/* Quiet Status Bar pinned below viewport */}
          <div
            role="status"
            aria-live="polite"
            className="flex h-10 shrink-0 items-center justify-between gap-4 rounded-xl border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-4 text-xs"
          >
            <div className="truncate font-mono">
              {lastLog ? (
                <span
                  style={{
                    color: lastLog.type === 'error' ? '#e5484d' : '#a1a1a6',
                  }}
                >
                  {lastLog.message}
                </span>
              ) : (
                <span className="text-[#85858b]">Telemetry 20 Hz</span>
              )}
            </div>
            <span className="hidden shrink-0 font-mono tabular-nums text-[#a1a1a6] sm:inline">
              {liveAngles.map((a, i) => `J${i} ${a.toFixed(1)}°`).join('  ·  ')}
            </span>
          </div>
        </section>

        {/* Fixed-Width Right Sidebar: Joints | Automation */}
        <aside className="flex min-h-0 w-full shrink-0 flex-col gap-2 lg:w-[320px]">
          <div
            role="tablist"
            aria-label="Control sidebar sections"
            className="flex h-8 shrink-0 items-center rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#19191b] p-1"
          >
            <button
              type="button"
              role="tab"
              aria-selected={sidebarTab === 'joints'}
              onClick={() => handleTabChange('joints')}
              className={`h-6 flex-1 rounded-[5px] text-xs font-medium transition-colors duration-150 ${
                sidebarTab === 'joints'
                  ? 'bg-[#232325] text-[#ededed] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                  : 'text-[#85858b] hover:text-[#ededed]'
              }`}
            >
              Joints
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={sidebarTab === 'automation'}
              onClick={() => handleTabChange('automation')}
              className={`h-6 flex-1 rounded-[5px] text-xs font-medium transition-colors duration-150 ${
                sidebarTab === 'automation'
                  ? 'bg-[#232325] text-[#e5a93c] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                  : 'text-[#85858b] hover:text-[#ededed]'
              }`}
            >
              Automation
            </button>
          </div>

          <div className="flex-1 min-h-0">
            {sidebarTab === 'joints' ? (
              <JointControls
                joints={joints}
                angles={targetAngles}
                liveAngles={liveAngles}
                speedDps={speedDps}
                state={armState}
                connected={connected}
                spatialMode={controlMode === 'spatial'}
                onAngleChange={handleAngleChange}
                onAngleCommit={handleAngleCommit}
                onSpeedChange={handleSpeedChange}
              />
            ) : (
              <div className="flex h-full flex-col rounded-xl border border-[rgba(237,237,237,0.08)] bg-[#19191b] p-3">
                <AutomationPanel
                  connected={connected}
                  locked={locked}
                  liveAngles={liveAngles}
                  settingsVersion={settingsVersion}
                  onModeChange={setAutomationMode}
                  onPoseApplied={(angles) => updateTargetAngles(angles)}
                  onOpenColorCalibration={() => setColorModalOpen(true)}
                />
              </div>
            )}
          </div>
        </aside>
      </main>

      {/* Floating Camera Window (only when not already embedded or in calibration/settings modal) */}
      <CameraPanel
        open={cameraOpen && sidebarTab === 'joints' && !colorModalOpen && !settingsOpen}
        available={telemetry?.camera_available ?? false}
        streamUrl={telemetry?.camera_available ? '/api/camera/stream' : null}
        sessionKey={cameraSessionKey}
        onClose={() => setCameraOpen(false)}
      />

      {/* Dedicated Color Calibration Modal */}
      <ColorCalibrationModal
        open={colorModalOpen}
        cameraAvailable={telemetry?.camera_available ?? false}
        connected={connected}
        onClose={() => setColorModalOpen(false)}
        onSaved={() => setSettingsVersion((v) => v + 1)}
      />

      {/* Hardware Settings Modal */}
      <SettingsModal
        open={settingsOpen}
        liveAngles={liveAngles}
        connected={connected}
        cameraAvailable={telemetry?.camera_available ?? false}
        onClose={() => setSettingsOpen(false)}
        onSaved={(updatedJoints) => {
          setJoints(updatedJoints);
          setSettingsVersion((v) => v + 1);
          updateTargetAngles((prev) =>
            prev.map((a, i) => {
              const cfg = updatedJoints[i];
              return cfg ? Math.max(cfg.min_angle, Math.min(cfg.max_angle, a)) : a;
            })
          );
        }}
      />
    </div>
  );
}

export default App;
