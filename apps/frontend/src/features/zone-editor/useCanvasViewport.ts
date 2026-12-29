import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
  type RefObject,
} from "react";
import type { NormalizedPoint } from "../../api/types";
import {
  pixelToNormalized,
  type PixelRect,
  type Size2D,
} from "../../lib/geometry";

export const MIN_ZOOM = 1;
export const MAX_ZOOM = 5;
export const BUTTON_ZOOM_STEP = 0.5;
export const WHEEL_ZOOM_STEP = 0.25;

export function clampZoom(value: number): number {
  const snapped = Math.round(value * 20) / 20;
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, snapped));
}

export function clampScroll(value: number, max: number): number {
  return Math.min(Math.max(0, max), Math.max(0, value));
}

export interface ZoomAnchor {
  offsetX: number;
  offsetY: number;
}

interface PanDragState {
  pointerId: number;
  startClientX: number;
  startClientY: number;
  startScrollLeft: number;
  startScrollTop: number;
}

interface PointerViewportPosition {
  inside: boolean;
  offsetX: number;
  offsetY: number;
}

interface PendingScrollAnchor {
  u: number;
  v: number;
  anchorX: number;
  anchorY: number;
}

export interface UseCanvasViewportOptions {
  cameraId?: string | null | undefined;
  frameRef: RefObject<HTMLDivElement | null>;
  containerSize: Size2D;
  mediaRect: PixelRect;
}

export interface UseCanvasViewportResult {
  viewportRef: RefObject<HTMLDivElement | null>;
  svgRef: RefObject<SVGSVGElement | null>;
  zoom: number;
  activePanMode: boolean;
  effectivePanMode: boolean;
  isPanning: boolean;
  applyZoom: (nextValue: number, anchor?: ZoomAnchor | null) => void;
  zoomIn: () => void;
  zoomOut: () => void;
  resetZoom: () => void;
  togglePanMode: () => void;
  clientToNormalized: (
    clientX: number,
    clientY: number,
  ) => NormalizedPoint | null;
  handleViewportMouseDown: (event: ReactMouseEvent<HTMLDivElement>) => void;
  handleViewportPointerDown: (event: ReactPointerEvent<HTMLDivElement>) => void;
  handleViewportPointerMove: (event: ReactPointerEvent<HTMLDivElement>) => void;
  handleViewportPointerLeave: () => void;
  handleViewportPointerUp: (event: ReactPointerEvent<HTMLDivElement>) => void;
}

export function useCanvasViewport({
  cameraId,
  frameRef,
  containerSize,
  mediaRect,
}: UseCanvasViewportOptions): UseCanvasViewportResult {
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const panDragRef = useRef<PanDragState | null>(null);
  const pointerPosRef = useRef<PointerViewportPosition>({
    inside: false,
    offsetX: 0,
    offsetY: 0,
  });
  const pendingScrollAnchorRef = useRef<PendingScrollAnchor | null>(null);
  const zoomRef = useRef(MIN_ZOOM);

  const [zoom, setZoom] = useState(MIN_ZOOM);
  const [panMode, setPanMode] = useState(false);
  const [spacePanHeld, setSpacePanHeld] = useState(false);
  const [isPanning, setIsPanning] = useState(false);

  useEffect(() => {
    zoomRef.current = zoom;
  }, [zoom]);

  const activePanMode = zoom > MIN_ZOOM && panMode;
  const effectivePanMode = zoom > MIN_ZOOM && (panMode || spacePanHeld);

  const applyZoom = useCallback(
    (nextValue: number, anchor?: ZoomAnchor | null) => {
      const clamped = clampZoom(nextValue);
      const prevZoom = zoomRef.current;

      if (clamped <= MIN_ZOOM) {
        pendingScrollAnchorRef.current = null;
        zoomRef.current = clamped;
        setZoom(clamped);
        setPanMode(false);
        setSpacePanHeld(false);
        setIsPanning(false);
        panDragRef.current = null;
        const viewportEl = viewportRef.current;
        if (viewportEl) {
          viewportEl.scrollLeft = 0;
          viewportEl.scrollTop = 0;
        }
        return;
      }

      const viewportEl = viewportRef.current;
      const frameEl = frameRef.current;
      if (viewportEl && frameEl && clamped !== prevZoom) {
        const vpW = viewportEl.clientWidth;
        const vpH = viewportEl.clientHeight;
        const frameW = frameEl.clientWidth;
        const frameH = frameEl.clientHeight;

        if (vpW > 0 && vpH > 0 && frameW > 0 && frameH > 0) {
          let anchorX: number;
          let anchorY: number;
          if (anchor) {
            anchorX = anchor.offsetX;
            anchorY = anchor.offsetY;
          } else if (pointerPosRef.current.inside) {
            anchorX = pointerPosRef.current.offsetX;
            anchorY = pointerPosRef.current.offsetY;
          } else {
            anchorX = vpW / 2;
            anchorY = vpH / 2;
          }

          pendingScrollAnchorRef.current = {
            u: (viewportEl.scrollLeft + anchorX) / frameW,
            v: (viewportEl.scrollTop + anchorY) / frameH,
            anchorX,
            anchorY,
          };
        }
      }

      zoomRef.current = clamped;
      setZoom(clamped);
    },
    [frameRef],
  );

  useLayoutEffect(() => {
    const viewportEl = viewportRef.current;
    const frameEl = frameRef.current;
    if (!viewportEl) {
      pendingScrollAnchorRef.current = null;
      return;
    }

    if (zoom <= MIN_ZOOM) {
      pendingScrollAnchorRef.current = null;
      viewportEl.scrollLeft = 0;
      viewportEl.scrollTop = 0;
      return;
    }

    const pending = pendingScrollAnchorRef.current;
    if (!pending || !frameEl) {
      return;
    }
    pendingScrollAnchorRef.current = null;

    const newFrameW = frameEl.clientWidth;
    const newFrameH = frameEl.clientHeight;
    if (newFrameW <= 0 || newFrameH <= 0) {
      return;
    }

    const maxScrollLeft = Math.max(0, newFrameW - viewportEl.clientWidth);
    const maxScrollTop = Math.max(0, newFrameH - viewportEl.clientHeight);
    viewportEl.scrollLeft = clampScroll(
      pending.u * newFrameW - pending.anchorX,
      maxScrollLeft,
    );
    viewportEl.scrollTop = clampScroll(
      pending.v * newFrameH - pending.anchorY,
      maxScrollTop,
    );
  }, [zoom, frameRef]);

  useEffect(() => {
    applyZoom(MIN_ZOOM);
  }, [cameraId, applyZoom]);

  useEffect(() => {
    const viewportEl = viewportRef.current;
    if (!viewportEl) {
      return;
    }

    const handleWheel = (event: WheelEvent): void => {
      event.preventDefault();
      const rect = viewportEl.getBoundingClientRect();
      const offsetX = event.clientX - rect.left;
      const offsetY = event.clientY - rect.top;
      pointerPosRef.current = { inside: true, offsetX, offsetY };
      const delta = event.deltaY < 0 ? WHEEL_ZOOM_STEP : -WHEEL_ZOOM_STEP;
      applyZoom(zoomRef.current + delta, { offsetX, offsetY });
    };

    viewportEl.addEventListener("wheel", handleWheel, { passive: false });
    return () => {
      viewportEl.removeEventListener("wheel", handleWheel);
    };
  }, [applyZoom]);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.code !== "Space" && event.key !== " ") {
        return;
      }
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (document.querySelector('[role="alertdialog"], [role="dialog"]')) {
        return;
      }
      if (target && (target.tagName === "BUTTON" || target.tagName === "A")) {
        return;
      }
      if (pointerPosRef.current.inside || zoomRef.current > MIN_ZOOM) {
        event.preventDefault();
        if (zoomRef.current > MIN_ZOOM) {
          setSpacePanHeld(true);
        }
      }
    };

    const handleKeyUp = (event: KeyboardEvent): void => {
      if (event.code === "Space" || event.key === " ") {
        setSpacePanHeld(false);
      }
    };

    const handleWindowBlur = (): void => {
      setSpacePanHeld(false);
    };

    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("keyup", handleKeyUp);
    window.addEventListener("blur", handleWindowBlur);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("keyup", handleKeyUp);
      window.removeEventListener("blur", handleWindowBlur);
    };
  }, []);

  const clientToNormalized = useCallback(
    (clientX: number, clientY: number): NormalizedPoint | null => {
      const svgEl = svgRef.current;
      if (!svgEl) {
        return null;
      }
      const bounds = svgEl.getBoundingClientRect();
      if (bounds.width <= 0 || bounds.height <= 0) {
        return null;
      }
      const viewX =
        ((clientX - bounds.left) / bounds.width) * containerSize.width;
      const viewY =
        ((clientY - bounds.top) / bounds.height) * containerSize.height;
      return pixelToNormalized(viewX, viewY, mediaRect);
    },
    [containerSize.width, containerSize.height, mediaRect],
  );

  const handleViewportMouseDown = useCallback(
    (event: ReactMouseEvent<HTMLDivElement>): void => {
      if (event.button === 1 && zoomRef.current > MIN_ZOOM) {
        event.preventDefault();
      }
    },
    [],
  );

  const handleViewportPointerDown = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>): void => {
      const isMiddlePan = zoom > MIN_ZOOM && event.button === 1;
      const isPrimaryPan = effectivePanMode && event.button === 0;
      if (!isMiddlePan && !isPrimaryPan) {
        return;
      }
      if (isMiddlePan) {
        event.preventDefault();
      }
      const viewportEl = viewportRef.current;
      if (!viewportEl) {
        return;
      }
      panDragRef.current = {
        pointerId: event.pointerId,
        startClientX: event.clientX,
        startClientY: event.clientY,
        startScrollLeft: viewportEl.scrollLeft,
        startScrollTop: viewportEl.scrollTop,
      };
      setIsPanning(true);
      if (typeof event.currentTarget.setPointerCapture === "function") {
        try {
          event.currentTarget.setPointerCapture(event.pointerId);
        } catch {
          // Ignore if pointer capture is unsupported.
        }
      }
    },
    [zoom, effectivePanMode],
  );

  const handleViewportPointerMove = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>): void => {
      const viewportEl = viewportRef.current;
      if (viewportEl) {
        const rect = viewportEl.getBoundingClientRect();
        pointerPosRef.current = {
          inside: true,
          offsetX: event.clientX - rect.left,
          offsetY: event.clientY - rect.top,
        };
      }

      const pan = panDragRef.current;
      if (!pan || pan.pointerId !== event.pointerId || !viewportEl) {
        return;
      }
      viewportEl.scrollLeft =
        pan.startScrollLeft - (event.clientX - pan.startClientX);
      viewportEl.scrollTop =
        pan.startScrollTop - (event.clientY - pan.startClientY);
    },
    [],
  );

  const handleViewportPointerLeave = useCallback((): void => {
    pointerPosRef.current = {
      inside: false,
      offsetX: 0,
      offsetY: 0,
    };
  }, []);

  const handleViewportPointerUp = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>): void => {
      if (panDragRef.current?.pointerId !== event.pointerId) {
        return;
      }
      if (typeof event.currentTarget.releasePointerCapture === "function") {
        try {
          event.currentTarget.releasePointerCapture(event.pointerId);
        } catch {
          // Ignore release errors.
        }
      }
      panDragRef.current = null;
      setIsPanning(false);
    },
    [],
  );

  const zoomIn = useCallback(() => {
    applyZoom(zoomRef.current + BUTTON_ZOOM_STEP);
  }, [applyZoom]);

  const zoomOut = useCallback(() => {
    applyZoom(zoomRef.current - BUTTON_ZOOM_STEP);
  }, [applyZoom]);

  const resetZoom = useCallback(() => {
    applyZoom(MIN_ZOOM);
  }, [applyZoom]);

  const togglePanMode = useCallback(() => {
    setPanMode((prev) => !prev);
  }, []);

  return {
    viewportRef,
    svgRef,
    zoom,
    activePanMode,
    effectivePanMode,
    isPanning,
    applyZoom,
    zoomIn,
    zoomOut,
    resetZoom,
    togglePanMode,
    clientToNormalized,
    handleViewportMouseDown,
    handleViewportPointerDown,
    handleViewportPointerMove,
    handleViewportPointerLeave,
    handleViewportPointerUp,
  };
}
