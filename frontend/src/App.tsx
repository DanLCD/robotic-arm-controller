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
    if (!telemetry?.targets) return;
    if (telemetry.state === 'ESTOPPED' || sidebarTab !== 'joints') {
      setTargetAngles(telemetry.targets);
    }
  }, [telemetry, sidebarTab]);

  const handleTabChange = (nextTab: 'joints' | 'automation') => {
    if (nextTab === 'joints' && telemetry) {
      setTargetAngles(telemetry.targets ?? telemetry.angles);
    }
    setSidebarTab(nextTab);
  };

  const handleAngleChange = (index: number, value: number) => {
    const next = [...targetAngles];
    next[index] = value;
    setTargetAngles(next);
    sendJoints(next, speedDps);
  };

  const handleSpeedChange = (speed: number) => {
    setSpeedDps(speed);
    sendJoints(targetAngles, speed);
  };

  const handleHome = () => {
    setTargetAngles(joints.map((j) => j.home_angle));
    sendHome();
  };

  const handleSpatialSolve = useCallback(
    (solution: IKSolution, isFinal: boolean) => {
      setTargetAngles(solution.angles);
      if (!liveSync) return;

      const now = performance.now();
      if (isFinal || now - lastSpatialSendRef.current >= SPATIAL_SEND_THROTTLE_MS) {
        lastSpatialSendRef.current = now;
        sendJoints(solution.angles, speedDps);
      }
    },
    [liveSync, sendJoints, speedDps]
  );

  const viewportAngles =
    controlMode === 'spatial' && !liveSync ? targetAngles : liveAngles;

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
            {sidebarTab === 'joints' ? (
              <div className="flex-1 min-h-0">
                <Arm3DViewport
                  joints={joints}
                  angles={viewportAngles}
                  state={armState}
                  controlMode={controlMode}
                  locked={locked}
                  liveSync={liveSync}
                  onLiveSyncChange={setLiveSync}
                  onSendPose={() => sendJoints(targetAngles, speedDps)}
                  onSpatialSolve={handleSpatialSolve}
                />
              </div>
            ) : (
              <>
                {automationMode === 'arm_pick' && (
                  <div className="min-h-0 w-full lg:w-[40%]">
                    <Arm3DViewport
                      joints={joints}
                      angles={viewportAngles}
                      state={armState}
                      controlMode={controlMode}
                      locked={locked}
                      liveSync={liveSync}
                      onLiveSyncChange={setLiveSync}
                      onSendPose={() => sendJoints(targetAngles, speedDps)}
                      onSpatialSolve={handleSpatialSolve}
                    />
                  </div>
                )}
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
              </>
            )}
          </div>

          {/* Quiet Status Bar pinned below viewport */}
          <div className="flex h-10 shrink-0 items-center justify-between gap-4 rounded-xl border border-[rgba(237,237,237,0.08)] bg-[#19191b] px-4 text-xs">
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
          <div className="flex h-8 shrink-0 items-center rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#19191b] p-1">
            <button
              type="button"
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
                  onPoseApplied={(angles) => setTargetAngles(angles)}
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
          setTargetAngles((prev) =>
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
