import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ExternalLink,
  GripHorizontal,
  PictureInPicture2,
  RefreshCw,
  VideoOff,
  X,
} from 'lucide-react';
import { MjpegImage } from './MjpegImage';

const API_BASE = import.meta.env.VITE_API_BASE ?? '';

interface CameraPanelProps {
  open: boolean;
  available: boolean;
  streamUrl?: string | null;
  sessionKey?: string;
  onClose: () => void;
}

const MIN_W = 280;
const MIN_H = 192;

function resolveStreamUrl(streamUrl: string | null | undefined, annotated: boolean): string | null {
  if (!streamUrl) return null;
  const base = streamUrl.startsWith('/') ? `${API_BASE}${streamUrl}` : streamUrl;
  if (!annotated) return base;
  return `${base}${base.includes('?') ? '&' : '?'}annotated=1`;
}

function appendNonce(url: string): string {
  const sep = url.includes('?') ? '&' : '?';
  return `${url}${sep}t=${Date.now()}_${Math.floor(Math.random() * 10000)}`;
}

interface EmbeddedCameraViewProps {
  available: boolean;
  streamUrl?: string | null;
  sessionKey?: string;
  defaultAnnotated?: boolean;
}

export function EmbeddedCameraView({
  available,
  streamUrl,
  sessionKey = '',
  defaultAnnotated = true,
}: EmbeddedCameraViewProps) {
  const [annotated, setAnnotated] = useState(defaultAnnotated);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [reconnecting, setReconnecting] = useState(false);

  const bumpStream = useCallback(() => {
    setReloadNonce((n) => n + 1);
  }, []);

  const effectiveStreamUrl = available ? resolveStreamUrl(streamUrl, annotated) : null;

  return (
    <div className="relative flex h-full w-full min-h-[340px] lg:min-h-0 flex-col overflow-hidden rounded-xl border border-[rgba(237,237,237,0.08)] bg-[#0f0f10]">
      {/* Header Overlay Bar */}
      <div className="flex h-10 shrink-0 items-center justify-between border-b border-[rgba(237,237,237,0.08)] bg-[#19191b] px-4">
        <div className="flex items-center gap-2">
          <span
            className="h-2 w-2 rounded-full"
            style={{ backgroundColor: available ? '#4cc38a' : '#85858b' }}
          />
          <span className="text-xs font-medium text-[#ededed]">Camera feed</span>
          <span className="font-mono text-xs text-[#85858b]">
            {reconnecting ? 'Reconnecting' : available ? 'Live' : 'Offline'}
          </span>
        </div>

        {available && (
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setAnnotated((v) => !v)}
              className={`h-7 rounded-md px-2.5 text-xs font-medium transition-colors duration-150 ${
                annotated
                  ? 'border border-[rgba(237,237,237,0.12)] bg-[#232325] text-[#e5a93c]'
                  : 'text-[#85858b] hover:bg-[#232325] hover:text-[#ededed]'
              }`}
            >
              Overlay
            </button>
            <button
              type="button"
              onClick={bumpStream}
              title="Reconnect camera stream"
              aria-label="Reconnect camera stream"
              className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#85858b] transition-colors duration-150 hover:bg-[#232325] hover:text-[#ededed]"
            >
              <RefreshCw size={15} strokeWidth={1.5} />
            </button>
          </div>
        )}
      </div>

      {/* Live Video Area */}
      <div className="flex flex-1 min-h-0 items-center justify-center bg-[#0f0f10] p-4">
        {available && effectiveStreamUrl ? (
          <MjpegImage
            src={effectiveStreamUrl}
            reloadKey={`${sessionKey}:${reloadNonce}`}
            onReconnectingChange={setReconnecting}
            alt="Raspberry Pi camera stream"
            className="h-full w-full rounded-lg object-contain"
          />
        ) : (
          <div className="flex flex-col items-center justify-center text-center">
            <VideoOff size={20} strokeWidth={1.5} className="mb-2 text-[#85858b]" />
            <p className="text-xs font-medium text-[#a1a1a6]">Camera offline</p>
            <p className="mt-1 text-xs text-[#85858b]">
              Connect a Raspberry Pi edge node to stream video
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

export function CameraPanel({ open, available, streamUrl, sessionKey = '', onClose }: CameraPanelProps) {
  const [pos, setPos] = useState({ x: 24, y: 72 });
  const [size, setSize] = useState({ width: 384, height: 256 });
  const [poppedOut, setPoppedOut] = useState(false);
  const [annotated, setAnnotated] = useState(false);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [reconnecting, setReconnecting] = useState(false);

  const popupRef = useRef<Window | null>(null);
  const sizeRef = useRef(size);
  sizeRef.current = size;
  const dragStateRef = useRef<{
    mode: 'move' | 'resize';
    startX: number;
    startY: number;
    origX: number;
    origY: number;
    origW: number;
    origH: number;
  } | null>(null);

  const bumpStream = useCallback(() => {
    setReloadNonce((n) => n + 1);
  }, []);

  // Pointer drag/resize handlers + window resize clamping (gated on open)
  useEffect(() => {
    if (!open) {
      dragStateRef.current = null;
      return;
    }

    const handlePointerMove = (e: PointerEvent) => {
      const drag = dragStateRef.current;
      if (!drag) return;

      const dx = e.clientX - drag.startX;
      const dy = e.clientY - drag.startY;

      if (drag.mode === 'move') {
        const maxX = Math.max(0, window.innerWidth - drag.origW);
        const maxY = Math.max(0, window.innerHeight - drag.origH);
        setPos({
          x: Math.max(0, Math.min(maxX, drag.origX + dx)),
          y: Math.max(0, Math.min(maxY, drag.origY + dy)),
        });
      } else {
        const maxW = Math.min(window.innerWidth * 0.85, window.innerWidth - drag.origX);
        const maxH = Math.min(window.innerHeight * 0.8, window.innerHeight - drag.origY);
        setSize({
          width: Math.max(MIN_W, Math.min(maxW, drag.origW + dx)),
          height: Math.max(MIN_H, Math.min(maxH, drag.origH + dy)),
        });
      }
    };

    const handlePointerEnd = () => {
      dragStateRef.current = null;
    };

    const handleResize = () => {
      const curSize = sizeRef.current;
      const maxX = Math.max(0, window.innerWidth - curSize.width);
      const maxY = Math.max(0, window.innerHeight - curSize.height);
      setPos((prev) => ({
        x: Math.max(0, Math.min(maxX, prev.x)),
        y: Math.max(0, Math.min(maxY, prev.y)),
      }));
    };

    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', handlePointerEnd);
    window.addEventListener('pointercancel', handlePointerEnd);
    window.addEventListener('resize', handleResize);
    return () => {
      dragStateRef.current = null;
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerEnd);
      window.removeEventListener('pointercancel', handlePointerEnd);
      window.removeEventListener('resize', handleResize);
    };
  }, [open]);

  const effectiveStreamUrl = resolveStreamUrl(streamUrl, annotated);

  // Pop-out window lifecycle (open/close only when open or poppedOut changes)
  useEffect(() => {
    if (!open || !poppedOut) {
      if (popupRef.current && !popupRef.current.closed) {
        const img = popupRef.current.document.getElementById('cam-stream') as HTMLImageElement | null;
        if (img) {
          img.src = '';
          img.removeAttribute('src');
        }
        popupRef.current.close();
      }
      popupRef.current = null;
      return;
    }

    const curSize = sizeRef.current;
    const win = window.open(
      '',
      'arm-controller-camera',
      `width=${Math.round(curSize.width)},height=${Math.round(curSize.height)},resizable=yes`
    );

    if (!win) {
      setPoppedOut(false);
      return;
    }

    popupRef.current = win;
    win.document.title = 'Camera feed — Arm Controller';
    win.document.body.style.margin = '0';
    win.document.body.style.background = '#0f0f10';
    win.document.body.style.color = '#ededed';
    win.document.body.style.fontFamily = "'IBM Plex Sans', system-ui, sans-serif";
    win.document.body.style.height = '100vh';
    win.document.body.style.display = 'flex';
    win.document.body.style.alignItems = 'center';
    win.document.body.style.justifyContent = 'center';

    const handleBeforeUnload = () => {
      const img = win.document.getElementById('cam-stream') as HTMLImageElement | null;
      if (img) {
        img.src = '';
        img.removeAttribute('src');
      }
      setPoppedOut(false);
    };
    win.addEventListener('beforeunload', handleBeforeUnload);

    return () => {
      win.removeEventListener('beforeunload', handleBeforeUnload);
      if (!win.closed) {
        const img = win.document.getElementById('cam-stream') as HTMLImageElement | null;
        if (img) {
          img.src = '';
          img.removeAttribute('src');
        }
        win.close();
      }
      if (popupRef.current === win) {
        popupRef.current = null;
      }
    };
  }, [open, poppedOut]);

  // Update pop-out window stream in-place via DOM APIs without closing/reopening the window
  useEffect(() => {
    const win = popupRef.current;
    if (!open || !poppedOut || !win || win.closed) return;

    const doc = win.document;
    let disposed = false;
    let switching = false;
    let attempt = 0;
    let retryTimer: number | null = null;

    const clearRetry = () => {
      if (retryTimer !== null) {
        window.clearTimeout(retryTimer);
        retryTimer = null;
      }
    };

    const clearBody = () => {
      const existing = doc.getElementById('cam-stream') as HTMLImageElement | null;
      if (existing) {
        existing.src = '';
        existing.removeAttribute('src');
      }
      while (doc.body.firstChild) {
        doc.body.removeChild(doc.body.firstChild);
      }
    };

    if (!available || !effectiveStreamUrl) {
      clearBody();
      const wrap = doc.createElement('div');
      wrap.style.textAlign = 'center';
      wrap.style.padding = '24px';

      const title = doc.createElement('div');
      title.style.fontSize = '14px';
      title.style.fontWeight = '500';
      title.style.color = '#a1a1a6';
      title.textContent = 'Camera offline';

      const sub = doc.createElement('div');
      sub.style.fontSize = '12px';
      sub.style.color = '#85858b';
      sub.style.marginTop = '8px';
      sub.textContent = 'Close this window to return to Arm Controller';

      wrap.appendChild(title);
      wrap.appendChild(sub);
      doc.body.appendChild(wrap);
      return;
    }

    let img = doc.getElementById('cam-stream') as HTMLImageElement | null;
    if (!img) {
      clearBody();
      img = doc.createElement('img');
      img.id = 'cam-stream';
      img.alt = 'Camera stream';
      img.style.width = '100%';
      img.style.height = '100%';
      img.style.objectFit = 'contain';
      doc.body.appendChild(img);
    }

    const openPopupStream = () => {
      if (disposed || !img || win.closed) return;
      switching = true;
      img.src = '';
      switching = false;
      img.src = appendNonce(effectiveStreamUrl);
    };

    const handleLoad = () => {
      if (disposed) return;
      clearRetry();
      attempt = 0;
    };

    const handleError = () => {
      if (disposed || switching || !img?.getAttribute('src') || win.closed) return;
      clearRetry();
      const delay = Math.min(6000, 1500 * 2 ** attempt);
      attempt = Math.min(attempt + 1, 2);
      retryTimer = window.setTimeout(() => {
        retryTimer = null;
        openPopupStream();
      }, delay);
    };

    img.addEventListener('load', handleLoad);
    img.addEventListener('error', handleError);
    openPopupStream();

    return () => {
      disposed = true;
      clearRetry();
      img?.removeEventListener('load', handleLoad);
      img?.removeEventListener('error', handleError);
    };
  }, [open, poppedOut, available, effectiveStreamUrl, sessionKey]);

  if (!open) return null;

  if (poppedOut) {
    return (
      <div
        style={{ left: pos.x, top: pos.y }}
        className="fixed z-50 flex items-center gap-3 rounded-xl border border-[rgba(237,237,237,0.12)] bg-[#19191b] px-3 py-2 shadow-[0_8px_24px_rgba(0,0,0,0.45)]"
      >
        <span className="text-xs text-[#a1a1a6]">Camera popped out</span>
        <button
          type="button"
          onClick={() => setPoppedOut(false)}
          className="inline-flex h-7 items-center gap-2 rounded-md border border-[rgba(237,237,237,0.12)] bg-[#232325] px-2 text-xs font-medium text-[#ededed] transition-colors duration-150 hover:bg-[#2c2c30]"
        >
          <PictureInPicture2 size={14} strokeWidth={1.5} className="text-[#a1a1a6]" />
          Pop in
        </button>
        <button
          type="button"
          onClick={() => {
            setPoppedOut(false);
            onClose();
          }}
          aria-label="Close camera"
          className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#85858b] transition-colors duration-150 hover:bg-[#232325] hover:text-[#ededed]"
        >
          <X size={16} strokeWidth={1.5} />
        </button>
      </div>
    );
  }

  return (
    <div
      style={{
        left: pos.x,
        top: pos.y,
        width: size.width,
        height: size.height,
      }}
      className="fixed z-50 flex flex-col overflow-hidden rounded-xl border border-[rgba(237,237,237,0.12)] bg-[#19191b] shadow-[0_12px_32px_rgba(0,0,0,0.5)]"
    >
      {/* Draggable Title Bar */}
      <div
        onPointerDown={(e) => {
          if ((e.target as HTMLElement).closest('button')) return;
          dragStateRef.current = {
            mode: 'move',
            startX: e.clientX,
            startY: e.clientY,
            origX: pos.x,
            origY: pos.y,
            origW: size.width,
            origH: size.height,
          };
        }}
        className="flex h-10 shrink-0 cursor-move select-none items-center justify-between border-b border-[rgba(237,237,237,0.08)] bg-[#141415] px-3"
      >
        <div className="flex items-center gap-2">
          <GripHorizontal size={16} strokeWidth={1.5} className="text-[#85858b]" />
          <span className="text-xs font-medium text-[#ededed]">Camera feed</span>
          <span className="font-mono text-xs text-[#85858b]">
            {reconnecting ? 'Reconnecting' : available ? 'Live' : 'Standby'}
          </span>
        </div>

        <div className="flex items-center gap-1">
          {available && (
            <>
              <button
                type="button"
                onClick={() => setAnnotated((v) => !v)}
                title="Toggle color detection ROI overlay"
                className={`h-7 rounded-md px-2 text-xs font-medium transition-colors duration-150 ${
                  annotated
                    ? 'bg-[#232325] text-[#e5a93c] border border-[rgba(237,237,237,0.12)]'
                    : 'text-[#85858b] hover:bg-[#232325] hover:text-[#ededed]'
                }`}
              >
                Overlay
              </button>
              <button
                type="button"
                onClick={bumpStream}
                title="Reconnect camera stream"
                aria-label="Reconnect camera stream"
                className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#85858b] transition-colors duration-150 hover:bg-[#232325] hover:text-[#ededed]"
              >
                <RefreshCw size={15} strokeWidth={1.5} />
              </button>
            </>
          )}
          <button
            type="button"
            onClick={() => setPoppedOut(true)}
            title="Pop out into separate window"
            aria-label="Pop out camera window"
            className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#85858b] transition-colors duration-150 hover:bg-[#232325] hover:text-[#ededed]"
          >
            <ExternalLink size={16} strokeWidth={1.5} />
          </button>
          <button
            type="button"
            onClick={onClose}
            title="Close camera window"
            aria-label="Close camera window"
            className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#85858b] transition-colors duration-150 hover:bg-[#232325] hover:text-[#ededed]"
          >
            <X size={16} strokeWidth={1.5} />
          </button>
        </div>
      </div>

      {/* Camera Content */}
      <div className="relative flex flex-1 min-h-0 items-center justify-center bg-[#0f0f10] p-4">
        {available && effectiveStreamUrl ? (
          <MjpegImage
            src={effectiveStreamUrl}
            reloadKey={`${sessionKey}:${reloadNonce}`}
            onReconnectingChange={setReconnecting}
            alt="Raspberry Pi camera stream"
            className="h-full w-full rounded-lg object-contain"
          />
        ) : (
          <div className="flex flex-col items-center justify-center text-center">
            <VideoOff size={18} strokeWidth={1.5} className="mb-2 text-[#85858b]" />
            <p className="text-xs font-medium text-[#a1a1a6]">Camera offline</p>
            <p className="mt-1 text-xs text-[#85858b]">
              Connect a Raspberry Pi edge node to stream video
            </p>
          </div>
        )}

        {/* Bottom-Right Resize Grip */}
        <div
          onPointerDown={(e) => {
            e.stopPropagation();
            dragStateRef.current = {
              mode: 'resize',
              startX: e.clientX,
              startY: e.clientY,
              origX: pos.x,
              origY: pos.y,
              origW: size.width,
              origH: size.height,
            };
          }}
          title="Drag to resize"
          className="absolute bottom-0 right-0 h-4 w-4 cursor-nwse-resize"
        >
          <svg
            viewBox="0 0 16 16"
            className="h-4 w-4 text-[#85858b] transition-colors duration-150 hover:text-[#ededed]"
            fill="currentColor"
          >
            <path d="M14 14H12V12H14V14ZM14 10H12V8H14V10ZM10 14H8V12H10V14Z" />
          </svg>
        </div>
      </div>
    </div>
  );
}
