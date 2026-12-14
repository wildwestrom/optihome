import { type RefObject, useEffect, useRef } from 'react';

const RESIZE_DEBOUNCE_MS = 150;

/**
 * Tracks the left viewport X coordinate (`getBoundingClientRect().left`) of an
 * element while `active` is true, reporting immediately on open/close and
 * debouncing window resize updates.
 */
export function useElementLeftEdge(
  ref: RefObject<HTMLElement | null>,
  active: boolean,
  onChange?: (leftPx: number | null) => void,
): void {
  const wasActiveRef = useRef(false);

  useEffect(() => {
    if (!onChange) {
      return;
    }
    if (!active) {
      if (wasActiveRef.current) {
        wasActiveRef.current = false;
        onChange(null);
      }
      return;
    }
    wasActiveRef.current = true;

    const reportLeftEdge = () => {
      const rect = ref.current?.getBoundingClientRect();
      if (rect && Number.isFinite(rect.width) && rect.width > 0) {
        onChange(Math.round(rect.left));
      }
    };

    let resizeTimerId: number | null = null;
    const handleResize = () => {
      if (resizeTimerId !== null) {
        window.clearTimeout(resizeTimerId);
      }
      resizeTimerId = window.setTimeout(() => {
        resizeTimerId = null;
        reportLeftEdge();
      }, RESIZE_DEBOUNCE_MS);
    };

    const rafId = window.requestAnimationFrame(reportLeftEdge);
    window.addEventListener('resize', handleResize);
    return () => {
      window.cancelAnimationFrame(rafId);
      if (resizeTimerId !== null) {
        window.clearTimeout(resizeTimerId);
      }
      window.removeEventListener('resize', handleResize);
    };
  }, [ref, active, onChange]);
}
