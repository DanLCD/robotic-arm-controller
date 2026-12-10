import { useEffect, useState } from 'react';
import {
  Home,
  Move3d,
  OctagonAlert,
  RefreshCw,
  RotateCcw,
  Settings,
  SlidersHorizontal,
  Video,
} from 'lucide-react';
import type { ArmState, DriverType, SerialPortInfo } from '../types/arm';
import type { ControlMode } from './Arm3DViewport';

interface TopBarProps {
  connected: boolean;
  state: ArmState;
  driver: DriverType;
  activePort: string | null;
  auxConnected?: boolean | null;
  ports: SerialPortInfo[];
  controlMode: ControlMode;
  cameraOpen: boolean;
  cameraAvailable: boolean;
  onControlModeChange: (mode: ControlMode) => void;
  onToggleCamera: () => void;
  onOpenSettings: () => void;
  onRefreshPorts: () => void;
  onSwitchDriver: (driver: DriverType, port?: string, piUrl?: string, piPort?: string) => void;
  onHome: () => void;
  onEstop: () => void;
  onReset: () => void;
}

/** Flat 2-bar articulated arm glyph in solid primary text color */
function ArmMark() {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 18 18"
      fill="none"
      className="shrink-0 text-[#ededed]"
      aria-hidden="true"
    >
      <path
        d="M3 15H11M6 15V11L10.5 7.5L14 9"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="6" cy="11" r="1.4" fill="currentColor" />
      <circle cx="10.5" cy="7.5" r="1.4" fill="currentColor" />
    </svg>
  );
}

function normalizePiAddress(raw: string): string {
  return raw
    .trim()
    .replace(/^(?:https?|wss?):\/\//i, '')
    .replace(/\/+$/, '')
    .toLowerCase();
}

function matchesPiEdgePort(activePort: string | null, piUrl: string): boolean {
  if (!activePort) return false;
  const target = normalizePiAddress(piUrl);
  if (!target) return false;
  return normalizePiAddress(activePort) === target;
}

function matchesHybridWifiPort(
  activePort: string | null,
  megaPort: string,
  piUrl: string
): boolean {
  if (!activePort || !megaPort) return false;
  const sepIdx = activePort.indexOf(' + ');
  if (sepIdx === -1) return false;
  const activeMega = activePort.slice(0, sepIdx).trim();
  const activePi = activePort.slice(sepIdx + 3);
  const targetPi = normalizePiAddress(piUrl);
  return activeMega === megaPort && Boolean(targetPi) && normalizePiAddress(activePi) === targetPi;
}

function stripBtPrefix(raw: string): string {
  return raw.trim().replace(/^BT:/i, '').trim();
}

function parseActiveConnection(
  driver: DriverType,
  activePort: string | null
): { port?: string; piBtPort?: string; piUrl?: string } {
  if (!activePort) return {};
  const trimmed = activePort.trim();
  if (!trimmed) return {};

  if (driver === 'serial') {
    return { port: trimmed };
  }
  if (driver === 'pi_bluetooth') {
    return { port: stripBtPrefix(trimmed) };
  }
  if (driver === 'pi_edge') {
    return { piUrl: trimmed.replace(/^https?:\/\//i, '').replace(/\/+$/, '') };
  }
  if (driver === 'mega_pi_wifi') {
    const sepIdx = trimmed.indexOf(' + ');
    if (sepIdx === -1) return { port: trimmed };
    const mega = trimmed.slice(0, sepIdx).trim();
    const pi = trimmed.slice(sepIdx + 3).trim().replace(/^https?:\/\//i, '').replace(/\/+$/, '');
    return { port: mega || undefined, piUrl: pi || undefined };
  }
  if (driver === 'mega_pi_bt') {
    const sepIdx = trimmed.indexOf(' + ');
    if (sepIdx === -1) return { port: trimmed };
    const mega = trimmed.slice(0, sepIdx).trim();
    const piBt = stripBtPrefix(trimmed.slice(sepIdx + 3));
    return { port: mega || undefined, piBtPort: piBt || undefined };
  }
  return {};
}

function readStoredString(key: string, fallback: string): string {
  try {
    return window.localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function writeStoredString(key: string, val: string): void {
  try {
    window.localStorage.setItem(key, val);
  } catch {
    // ignore storage errors
  }
}

export function TopBar({
  connected,
  state,
  driver,
  activePort,
  auxConnected = null,
  ports,
  controlMode,
  cameraOpen,
  cameraAvailable,
  onControlModeChange,
  onToggleCamera,
  onOpenSettings,
  onRefreshPorts,
  onSwitchDriver,
  onHome,
  onEstop,
  onReset,
}: TopBarProps) {
  const [selectedPort, setSelectedPort] = useState<string>(() =>
    readStoredString('arm_selected_port', ports[0]?.device ?? '')
  );
  const [selectedPiBtPort, setSelectedPiBtPort] = useState<string>(() =>
    readStoredString('arm_selected_pi_bt_port', ports[1]?.device ?? '')
  );
  const [selectedMode, setSelectedMode] = useState<DriverType>(driver);
  const [piUrl, setPiUrl] = useState<string>(() =>
    readStoredString('arm_pi_url', 'raspberrypi.local:8001')
  );

  const handleSelectedPortChange = (val: string) => {
    setSelectedPort(val);
    writeStoredString('arm_selected_port', val);
  };

  const handleSelectedPiBtPortChange = (val: string) => {
    setSelectedPiBtPort(val);
    writeStoredString('arm_selected_pi_bt_port', val);
  };

  const handlePiUrlChange = (val: string) => {
    setPiUrl(val);
    writeStoredString('arm_pi_url', val);
  };

  // Sync mode and transport selectors whenever the active backend driver/port updates (e.g. on page reload)
  useEffect(() => {
    setSelectedMode(driver);
    const parsed = parseActiveConnection(driver, activePort);
    if (parsed.port) {
      setSelectedPort(parsed.port);
      writeStoredString('arm_selected_port', parsed.port);
    }
    if (parsed.piBtPort) {
      setSelectedPiBtPort(parsed.piBtPort);
      writeStoredString('arm_selected_pi_bt_port', parsed.piBtPort);
    }
    if (parsed.piUrl) {
      setPiUrl(parsed.piUrl);
      writeStoredString('arm_pi_url', parsed.piUrl);
    }
  }, [driver, activePort]);

  const statusDotColor = (() => {
    if (!connected || state === 'DISCONNECTED') return '#85858b';
    if (state === 'ESTOPPED') return '#e5484d';
    if (state === 'MOVING') return '#e5a93c';
    return '#4cc38a';
  })();

  const statusLabel = (() => {
    if (!connected) return 'Reconnecting';
    if (state === 'ESTOPPED') return 'E-stopped';
    if (state === 'MOVING') return 'Moving';
    if (state === 'READY') return 'Ready';
    return 'Offline';
  })();

  const activeParsed = parseActiveConnection(driver, activePort);
  const hasSelectedPort = ports.some((p) => p.device === selectedPort);
  const effectivePort = hasSelectedPort
    ? selectedPort
    : activeParsed.port && ports.some((p) => p.device === activeParsed.port)
      ? activeParsed.port
      : ports[0]?.device ?? '';

  const hasSelectedPiBtPort = ports.some((p) => p.device === selectedPiBtPort);
  const effectivePiBtPort = hasSelectedPiBtPort
    ? selectedPiBtPort
    : activeParsed.piBtPort && ports.some((p) => p.device === activeParsed.piBtPort)
      ? activeParsed.piBtPort
      : ports.find((p) => p.device !== effectivePort)?.device ?? ports[0]?.device ?? '';

  const isHybridDriver = driver === 'mega_pi_wifi' || driver === 'mega_pi_bt';
  const hybridNeedsReconnect =
    isHybridDriver && (state === 'DISCONNECTED' || auxConnected === false);

  return (
    <header className="shrink-0 flex min-h-14 flex-wrap items-center justify-between gap-3 border-b border-[rgba(237,237,237,0.08)] bg-[#19191b] px-4 py-2">
      {/* Left: Flat Wordmark + Quiet Status */}
      <div className="flex items-center gap-3">
        <div className="flex items-center gap-2">
          <ArmMark />
          <h1 className="text-[15px] font-medium text-[#ededed]">Arm Controller</h1>
        </div>

        <span className="h-4 w-px bg-[rgba(237,237,237,0.08)]" />

        <div
          role="status"
          aria-live="polite"
          className="flex items-center gap-2 text-xs text-[#a1a1a6]"
        >
          <span
            className="h-2 w-2 rounded-full shrink-0"
            style={{ backgroundColor: statusDotColor }}
          />
          <span className="font-medium text-[#ededed]">{statusLabel}</span>
          {activePort && (
            <span className="font-mono text-[#85858b]">{activePort}</span>
          )}
          {isHybridDriver && auxConnected === false && (
            <span className="rounded bg-[#e5a93c]/15 px-1.5 py-0.5 text-[11px] font-medium text-[#e5a93c]">
              Pi offline
            </span>
          )}
        </div>
      </div>

      {/* Center: Mode Switcher + Camera Window Toggle */}
      <div className="flex items-center gap-2">
        <div className="flex h-8 items-center rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] p-1">
          <button
            type="button"
            onClick={() => onControlModeChange('joint')}
            className={`inline-flex h-6 items-center gap-2 rounded-[5px] px-3 text-xs font-medium transition-colors duration-150 ${
              controlMode === 'joint'
                ? 'bg-[#232325] text-[#ededed] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                : 'text-[#85858b] hover:text-[#ededed]'
            }`}
          >
            <SlidersHorizontal size={14} strokeWidth={1.5} />
            Joint
          </button>
          <button
            type="button"
            onClick={() => onControlModeChange('spatial')}
            className={`inline-flex h-6 items-center gap-2 rounded-[5px] px-3 text-xs font-medium transition-colors duration-150 ${
              controlMode === 'spatial'
                ? 'bg-[#232325] text-[#e5a93c] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                : 'text-[#85858b] hover:text-[#ededed]'
            }`}
          >
            <Move3d size={14} strokeWidth={1.5} />
            Spatial
          </button>
        </div>

        <button
          type="button"
          onClick={onToggleCamera}
          title="Toggle camera"
          aria-label="Toggle camera"
          className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-colors duration-150 ${
            cameraOpen
              ? 'border-[rgba(237,237,237,0.16)] bg-[#232325] text-[#ededed] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
              : 'border-[rgba(237,237,237,0.08)] bg-[#141415] text-[#a1a1a6] hover:text-[#ededed]'
          }`}
        >
          <Video size={16} strokeWidth={1.5} className="text-[#85858b]" />
          <span
            className="h-1.5 w-1.5 rounded-full"
            style={{ backgroundColor: cameraAvailable ? '#4cc38a' : '#85858b' }}
          />
        </button>

        <button
          type="button"
          onClick={onOpenSettings}
          title="Hardware settings"
          aria-label="Open hardware settings"
          className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] text-[#a1a1a6] transition-colors duration-150 hover:border-[rgba(237,237,237,0.16)] hover:text-[#ededed]"
        >
          <Settings size={16} strokeWidth={1.5} />
        </button>
      </div>

      {/* Right: Transport & Motion Controls */}
      <div className="flex flex-wrap items-center gap-2">
        <select
          value={selectedMode}
          onChange={(e) => {
            const next = e.target.value as DriverType;
            setSelectedMode(next);
            if (next === 'mock') {
              onSwitchDriver('mock');
            } else if ((next === 'serial' || next === 'pi_bluetooth') && effectivePort) {
              onSwitchDriver(next, effectivePort);
            } else if (next === 'pi_edge' && piUrl.trim()) {
              onSwitchDriver('pi_edge', undefined, piUrl.trim());
            }
          }}
          disabled={!connected}
          aria-label="Driver mode"
          className="h-8 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] px-2 text-xs text-[#ededed] transition-colors duration-150 hover:border-[rgba(237,237,237,0.16)] disabled:opacity-40"
        >
          <option value="mock">Simulator</option>
          <option value="serial">Arduino Mega</option>
          <option value="pi_edge">Raspberry Pi (Wi-Fi)</option>
          <option value="pi_bluetooth">Raspberry Pi (Bluetooth)</option>
          <option value="mega_pi_wifi">Mega + Pi (Wi-Fi)</option>
          <option value="mega_pi_bt">Mega + Pi (Bluetooth)</option>
        </select>

        {selectedMode === 'mega_pi_wifi' ? (
          <div className="flex flex-wrap items-center gap-1">
            <select
              value={effectivePort}
              onChange={(e) => handleSelectedPortChange(e.target.value)}
              disabled={!connected || ports.length === 0}
              aria-label="Arduino Mega COM port"
              title="Arduino Mega USB COM port"
              className="h-8 w-36 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] px-2 font-mono text-xs text-[#ededed] transition-colors duration-150 hover:border-[rgba(237,237,237,0.16)] disabled:opacity-40"
            >
              {ports.length === 0 ? (
                <option value="">No Mega port</option>
              ) : (
                ports.map((p) => (
                  <option key={p.device} value={p.device}>
                    Mega: {p.device} — {p.description}
                  </option>
                ))
              )}
            </select>
            <button
              type="button"
              onClick={onRefreshPorts}
              title="Refresh serial & Bluetooth ports"
              aria-label="Refresh serial & Bluetooth ports"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] text-[#a1a1a6] transition-colors duration-150 hover:border-[rgba(237,237,237,0.16)] hover:text-[#ededed]"
            >
              <RefreshCw size={16} strokeWidth={1.5} />
            </button>
            <input
              type="text"
              value={piUrl}
              onChange={(e) => handlePiUrlChange(e.target.value)}
              placeholder="Pi: 192.168.1.50:8001"
              aria-label="Raspberry Pi address"
              title="Raspberry Pi Wi-Fi address"
              disabled={!connected}
              className="h-8 w-40 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] px-2 font-mono text-xs text-[#ededed] placeholder:text-[#85858b] transition-colors duration-150 hover:border-[rgba(237,237,237,0.16)] disabled:opacity-40"
            />
            {(driver !== 'mega_pi_wifi' ||
              hybridNeedsReconnect ||
              !matchesHybridWifiPort(activePort, effectivePort, piUrl)) && (
              <button
                type="button"
                onClick={() =>
                  onSwitchDriver('mega_pi_wifi', effectivePort, piUrl.trim())
                }
                disabled={!connected || !effectivePort || !piUrl.trim()}
                className={`inline-flex h-8 items-center rounded-lg px-3 text-xs font-medium transition-colors duration-150 disabled:opacity-40 ${
                  driver === 'mega_pi_wifi' && hybridNeedsReconnect
                    ? 'bg-[#e5a93c] text-[#141415] hover:bg-[#edb854]'
                    : 'border border-[rgba(237,237,237,0.16)] bg-[#232325] text-[#ededed] hover:bg-[#2c2c30]'
                }`}
              >
                {driver === 'mega_pi_wifi' && hybridNeedsReconnect
                  ? 'Reconnect'
                  : 'Connect'}
              </button>
            )}
          </div>
        ) : selectedMode === 'mega_pi_bt' ? (
          <div className="flex flex-wrap items-center gap-1">
            <select
              value={effectivePort}
              onChange={(e) => handleSelectedPortChange(e.target.value)}
              disabled={!connected || ports.length === 0}
              aria-label="Arduino Mega COM port"
              title="Arduino Mega USB COM port"
              className="h-8 w-36 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] px-2 font-mono text-xs text-[#ededed] transition-colors duration-150 hover:border-[rgba(237,237,237,0.16)] disabled:opacity-40"
            >
              {ports.length === 0 ? (
                <option value="">No Mega port</option>
              ) : (
                ports.map((p) => (
                  <option key={p.device} value={p.device}>
                    Mega: {p.device} — {p.description}
                  </option>
                ))
              )}
            </select>
            <select
              value={effectivePiBtPort}
              onChange={(e) => handleSelectedPiBtPortChange(e.target.value)}
              disabled={!connected || ports.length === 0}
              aria-label="Raspberry Pi Bluetooth COM port"
              title="Raspberry Pi Bluetooth COM port"
              className="h-8 w-36 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] px-2 font-mono text-xs text-[#ededed] transition-colors duration-150 hover:border-[rgba(237,237,237,0.16)] disabled:opacity-40"
            >
              {ports.length === 0 ? (
                <option value="">No Pi BT port</option>
              ) : (
                ports.map((p) => (
                  <option key={p.device} value={p.device}>
                    Pi BT: {p.device} — {p.description}
                  </option>
                ))
              )}
            </select>
            <button
              type="button"
              onClick={onRefreshPorts}
              title="Refresh serial & Bluetooth ports"
              aria-label="Refresh serial & Bluetooth ports"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] text-[#a1a1a6] transition-colors duration-150 hover:border-[rgba(237,237,237,0.16)] hover:text-[#ededed]"
            >
              <RefreshCw size={16} strokeWidth={1.5} />
            </button>
            {(driver !== 'mega_pi_bt' ||
              hybridNeedsReconnect ||
              activePort !== `${effectivePort} + BT:${effectivePiBtPort}`) && (
              <button
                type="button"
                onClick={() =>
                  onSwitchDriver('mega_pi_bt', effectivePort, undefined, effectivePiBtPort)
                }
                disabled={
                  !connected ||
                  !effectivePort ||
                  !effectivePiBtPort ||
                  effectivePort === effectivePiBtPort
                }
                title={
                  effectivePort && effectivePort === effectivePiBtPort
                    ? 'Select two different COM ports for Mega and Raspberry Pi Bluetooth'
                    : undefined
                }
                className={`inline-flex h-8 items-center rounded-lg px-3 text-xs font-medium transition-colors duration-150 disabled:opacity-40 ${
                  driver === 'mega_pi_bt' && hybridNeedsReconnect
                    ? 'bg-[#e5a93c] text-[#141415] hover:bg-[#edb854]'
                    : 'border border-[rgba(237,237,237,0.16)] bg-[#232325] text-[#ededed] hover:bg-[#2c2c30]'
                }`}
              >
                {driver === 'mega_pi_bt' && hybridNeedsReconnect
                  ? 'Reconnect'
                  : 'Connect'}
              </button>
            )}
          </div>
        ) : selectedMode === 'pi_edge' ? (
          <div className="flex items-center gap-1">
            <input
              type="text"
              value={piUrl}
              onChange={(e) => handlePiUrlChange(e.target.value)}
              placeholder="192.168.1.50:8001"
              aria-label="Raspberry Pi address"
              disabled={!connected}
              className="h-8 w-44 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] px-2 font-mono text-xs text-[#ededed] placeholder:text-[#85858b] transition-colors duration-150 hover:border-[rgba(237,237,237,0.16)] disabled:opacity-40"
            />
            {(driver !== 'pi_edge' ||
              state === 'DISCONNECTED' ||
              !matchesPiEdgePort(activePort, piUrl)) && (
              <button
                type="button"
                onClick={() => onSwitchDriver('pi_edge', undefined, piUrl.trim())}
                disabled={!connected || !piUrl.trim()}
                className={`inline-flex h-8 items-center rounded-lg px-3 text-xs font-medium transition-colors duration-150 disabled:opacity-40 ${
                  driver === 'pi_edge' && state === 'DISCONNECTED'
                    ? 'bg-[#e5a93c] text-[#141415] hover:bg-[#edb854]'
                    : 'border border-[rgba(237,237,237,0.16)] bg-[#232325] text-[#ededed] hover:bg-[#2c2c30]'
                }`}
              >
                {driver === 'pi_edge' && state === 'DISCONNECTED'
                  ? 'Reconnect'
                  : 'Connect'}
              </button>
            )}
          </div>
        ) : (
          <div className="flex items-center gap-1">
            <select
              value={effectivePort}
              onChange={(e) => handleSelectedPortChange(e.target.value)}
              disabled={!connected || ports.length === 0}
              aria-label={selectedMode === 'pi_bluetooth' ? 'Bluetooth COM port' : 'Serial port'}
              className="h-8 w-44 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] px-2 font-mono text-xs text-[#ededed] transition-colors duration-150 hover:border-[rgba(237,237,237,0.16)] disabled:opacity-40"
            >
              {ports.length === 0 ? (
                <option value="">No ports</option>
              ) : (
                ports.map((p) => (
                  <option key={p.device} value={p.device}>
                    {p.device} — {p.description}
                  </option>
                ))
              )}
            </select>
            <button
              type="button"
              onClick={onRefreshPorts}
              title="Refresh serial & Bluetooth ports"
              aria-label="Refresh serial & Bluetooth ports"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#141415] text-[#a1a1a6] transition-colors duration-150 hover:border-[rgba(237,237,237,0.16)] hover:text-[#ededed]"
            >
              <RefreshCw size={16} strokeWidth={1.5} />
            </button>
            {effectivePort &&
              (driver !== (selectedMode === 'pi_bluetooth' ? 'pi_bluetooth' : 'serial') ||
                state === 'DISCONNECTED' ||
                (activePort !== effectivePort && activePort !== `BT:${effectivePort}`)) && (
                <button
                  type="button"
                  onClick={() => {
                    const targetDriver =
                      selectedMode === 'pi_bluetooth' ? 'pi_bluetooth' : 'serial';
                    setSelectedMode(targetDriver);
                    onSwitchDriver(targetDriver, effectivePort);
                  }}
                  disabled={!connected}
                  className={`inline-flex h-8 items-center rounded-lg px-3 text-xs font-medium transition-colors duration-150 disabled:opacity-40 ${
                    (driver === 'serial' || driver === 'pi_bluetooth') &&
                    state === 'DISCONNECTED'
                      ? 'bg-[#e5a93c] text-[#141415] hover:bg-[#edb854]'
                      : 'border border-[rgba(237,237,237,0.16)] bg-[#232325] text-[#ededed] hover:bg-[#2c2c30]'
                  }`}
                >
                  {(driver === 'serial' || driver === 'pi_bluetooth') &&
                  state === 'DISCONNECTED'
                    ? 'Reconnect'
                    : 'Connect'}
                </button>
              )}
          </div>
        )}

        <span className="hidden h-4 w-px bg-[rgba(237,237,237,0.08)] sm:block" />

        <button
          type="button"
          onClick={onHome}
          disabled={!connected || state === 'ESTOPPED' || state === 'DISCONNECTED'}
          className="inline-flex h-8 items-center gap-2 rounded-lg border border-[rgba(237,237,237,0.08)] bg-[#232325] px-3 text-xs font-medium text-[#ededed] shadow-[inset_0_1px_0_rgba(255,255,255,0.06)] transition-[background-color,transform] duration-150 hover:bg-[#2c2c30] active:scale-[0.98] disabled:opacity-40"
        >
          <Home size={16} strokeWidth={1.5} className="text-[#a1a1a6]" />
          Home
        </button>

        {state === 'ESTOPPED' && (
          <button
            type="button"
            onClick={onReset}
            disabled={!connected}
            className="inline-flex h-8 items-center gap-2 rounded-lg bg-[#e5a93c] px-3 text-xs font-medium text-[#141415] transition-[background-color,transform] duration-150 hover:bg-[#edb854] active:scale-[0.98] disabled:opacity-40"
          >
            <RotateCcw size={16} strokeWidth={1.5} />
            Reset
          </button>
        )}

        <button
          type="button"
          onClick={onEstop}
          disabled={!connected}
          className="inline-flex h-8 items-center gap-2 rounded-lg bg-[#e5484d] px-3 text-xs font-medium text-[#ededed] transition-[background-color,transform] duration-150 hover:bg-[#ec5d62] active:scale-[0.98] disabled:opacity-40"
        >
          <OctagonAlert size={16} strokeWidth={1.5} />
          E-stop
        </button>
      </div>
    </header>
  );
}
