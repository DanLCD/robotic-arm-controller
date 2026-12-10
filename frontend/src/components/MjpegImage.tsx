import { useLayoutEffect, useRef, type CSSProperties } from 'react';

export interface MjpegImageProps {
  src: string | null;
  alt: string;
  reloadKey?: string | number;
  className?: string;
  style?: CSSProperties;
  draggable?: boolean;
  onReconnectingChange?: (reconnecting: boolean) => void;
}

const BASE_RETRY_MS = 1500;
const MAX_RETRY_MS = 6000;

function withCacheBuster(url: string): string {
  const sep = url.includes('?') ? '&' : '?';
  const nonce = `${Date.now()}_${Math.floor(Math.random() * 10000)}`;
  return `${url}${sep}t=${nonce}`;
}

export function MjpegImage({
  src,
  alt,
  reloadKey,
  className,
  style,
  draggable,
  onReconnectingChange,
}: MjpegImageProps) {
  const imgRef = useRef<HTMLImageElement | null>(null);
  const onReconnectingRef = useRef(onReconnectingChange);
  onReconnectingRef.current = onReconnectingChange;

  useLayoutEffect(() => {
    const img = imgRef.current;
    if (!img) return;

    let disposed = false;
    let switching = false;
    let attempt = 0;
    let pendingWhenVisible = false;
    let retryTimer: number | null = null;

    const clearRetry = () => {
      if (retryTimer !== null) {
        window.clearTimeout(retryTimer);
        retryTimer = null;
      }
    };

    const closeStream = () => {
      switching = true;
      img.src = '';
      img.removeAttribute('src');
      switching = false;
    };

    const openStream = (url: string) => {
      if (disposed) return;
      switching = true;
      img.src = '';
      switching = false;
      img.src = withCacheBuster(url);
    };

    if (!src) {
      closeStream();
      onReconnectingRef.current?.(false);
      return () => {
        disposed = true;
        clearRetry();
        closeStream();
      };
    }

    const handleLoad = () => {
      if (disposed) return;
      clearRetry();
      attempt = 0;
      pendingWhenVisible = false;
      onReconnectingRef.current?.(false);
    };

    const scheduleRetry = () => {
      clearRetry();
      if (disposed) return;
      if (document.hidden) {
        pendingWhenVisible = true;
        return;
      }
      const delay = Math.min(MAX_RETRY_MS, BASE_RETRY_MS * 2 ** attempt);
      attempt = Math.min(attempt + 1, 2);
      retryTimer = window.setTimeout(() => {
        retryTimer = null;
        if (disposed) return;
        if (document.hidden) {
          pendingWhenVisible = true;
          return;
        }
        openStream(src);
      }, delay);
    };

    const handleError = () => {
      if (disposed || switching || !img.getAttribute('src')) return;
      onReconnectingRef.current?.(true);
      scheduleRetry();
    };

    const handleVisibilityChange = () => {
      if (!document.hidden && pendingWhenVisible && !disposed) {
        pendingWhenVisible = false;
        openStream(src);
      }
    };

    img.addEventListener('load', handleLoad);
    img.addEventListener('error', handleError);
    document.addEventListener('visibilitychange', handleVisibilityChange);

    openStream(src);

    return () => {
      disposed = true;
      clearRetry();
      img.removeEventListener('load', handleLoad);
      img.removeEventListener('error', handleError);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      closeStream();
    };
  }, [src, reloadKey]);

  return (
    <img
      ref={imgRef}
      alt={alt}
      className={className}
      style={style}
      draggable={draggable}
    />
  );
}
