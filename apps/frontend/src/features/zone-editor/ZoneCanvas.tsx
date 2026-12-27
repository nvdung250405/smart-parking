import {
  AlertTriangle,
  CheckSquare,
  Eye,
  EyeOff,
  Hand,
  Minus,
  Plus,
  Redo2,
  RefreshCw,
  Trash2,
  Undo2,
} from "lucide-react";
import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import type {
  NormalizedPoint,
  ZoneResponse,
  ZoneType,
} from "../../api/types";
import { useContainedMediaRect } from "../../hooks/useContainedMediaRect";
import {
  normalizedToPixel,
  pixelToNormalized,
  polygonCentroid,
  roundNormalized,
  translatePolygonClamped,
} from "../../lib/geometry";

export type ZoneEditorMode = "draw" | "edit";

export interface ZoneCanvasProps {
  cameraId?: string | null;
  blobUrl: string | null;
  snapshotLoading: boolean;
  snapshotError: string | null;
  snapshotOffline: boolean;
  zones: readonly ZoneResponse[];
  selectedZoneId: string | null;
  mode: ZoneEditorMode;
  activeZoneType: ZoneType;
  draftPolygon: readonly NormalizedPoint[];
  draftClosed: boolean;
  canUndo?: boolean | undefined;
  canRedo?: boolean | undefined;
  onSelectZone: (zone: ZoneResponse) => void;
  onAddDraftPoint: (point: NormalizedPoint) => void;
  onUndo: () => void;
  onRedo: () => void;
  onClearDraft: () => void;
  onCloseDraft: () => void;
  onMoveVertex: (index: number, point: NormalizedPoint) => void;
  onPreviewVertex?: ((index: number, point: NormalizedPoint) => void) | undefined;
  onPreviewPolygon?: ((nextPolygon: NormalizedPoint[]) => void) | undefined;
  onCommitPolygon?:
    | ((before: readonly NormalizedPoint[], after: readonly NormalizedPoint[]) => void)
    | undefined;
  onTranslatePolygon: (nextPolygon: NormalizedPoint[]) => void;
  onReloadSnapshot: () => void;
}

interface PolygonDragState {
  pointerId: number;
  startPoint: NormalizedPoint;
  startPolygon: readonly NormalizedPoint[];
  lastPolygon: readonly NormalizedPoint[];
}

interface VertexDragState {
  pointerId: number;
  index: number;
  startPolygon: readonly NormalizedPoint[];
  lastPolygon: readonly NormalizedPoint[];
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

interface ZoomAnchor {
  offsetX: number;
  offsetY: number;
}

interface PendingScrollAnchor {
  u: number;
  v: number;
  anchorX: number;
  anchorY: number;
}

const MIN_ZOOM = 1;
const MAX_ZOOM = 5;
const BUTTON_ZOOM_STEP = 0.5;
const WHEEL_ZOOM_STEP = 0.25;

function clampZoom(value: number): number {
  const snapped = Math.round(value * 20) / 20;
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, snapped));
}

function clampScroll(value: number, max: number): number {
  return Math.min(Math.max(0, max), Math.max(0, value));
}

function estimatePillWidth(text: string): number {
  return Math.max(36, Math.round(text.length * 6.2 + 12));
}

type PendingPreviewUpdate =
  | { kind: "polygon"; polygon: NormalizedPoint[] }
  | { kind: "vertex"; index: number; point: NormalizedPoint };

export const ZoneCanvas = memo(function ZoneCanvas({
  cameraId,
  blobUrl,
  snapshotLoading,
  snapshotError,
  snapshotOffline,
  zones,
  selectedZoneId,
  mode,
  activeZoneType,
  draftPolygon,
  draftClosed,
  canUndo = false,
  canRedo = false,
  onSelectZone,
  onAddDraftPoint,
  onUndo,
  onRedo,
  onClearDraft,
  onCloseDraft,
  onMoveVertex,
  onPreviewVertex,
  onPreviewPolygon,
  onCommitPolygon,
  onTranslatePolygon,
  onReloadSnapshot,
}: ZoneCanvasProps) {
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const polygonDragRef = useRef<PolygonDragState | null>(null);
  const vertexDragRef = useRef<VertexDragState | null>(null);
  const panDragRef = useRef<PanDragState | null>(null);
  const pointerPosRef = useRef<PointerViewportPosition>({
    inside: false,
    offsetX: 0,
    offsetY: 0,
  });
  const pendingScrollAnchorRef = useRef<PendingScrollAnchor | null>(null);
  const zoomRef = useRef(MIN_ZOOM);
  const previewRafRef = useRef<number | null>(null);
  const pendingPreviewRef = useRef<PendingPreviewUpdate | null>(null);
  const onPreviewPolygonRef = useRef(onPreviewPolygon);
  const onTranslatePolygonRef = useRef(onTranslatePolygon);
  const onPreviewVertexRef = useRef(onPreviewVertex);
  const onMoveVertexRef = useRef(onMoveVertex);
  onPreviewPolygonRef.current = onPreviewPolygon;
  onTranslatePolygonRef.current = onTranslatePolygon;
  onPreviewVertexRef.current = onPreviewVertex;
  onMoveVertexRef.current = onMoveVertex;

  const flushPendingPreview = useCallback((): void => {
    if (previewRafRef.current !== null) {
      if (
        typeof window !== "undefined" &&
        typeof window.cancelAnimationFrame === "function"
      ) {
        window.cancelAnimationFrame(previewRafRef.current);
      }
      previewRafRef.current = null;
    }
    const pending = pendingPreviewRef.current;
    if (!pending) {
      return;
    }
    pendingPreviewRef.current = null;
    if (pending.kind === "polygon") {
      if (onPreviewPolygonRef.current) {
        onPreviewPolygonRef.current(pending.polygon);
      } else {
        onTranslatePolygonRef.current(pending.polygon);
      }
    } else {
      if (onPreviewVertexRef.current) {
        onPreviewVertexRef.current(pending.index, pending.point);
      } else {
        onMoveVertexRef.current(pending.index, pending.point);
      }
    }
  }, []);

  const schedulePreview = useCallback(
    (next: PendingPreviewUpdate): void => {
      pendingPreviewRef.current = next;
      if (
        typeof window === "undefined" ||
        typeof window.requestAnimationFrame !== "function"
      ) {
        flushPendingPreview();
        return;
      }
      if (previewRafRef.current === null) {
        previewRafRef.current = window.requestAnimationFrame(() => {
          previewRafRef.current = null;
          flushPendingPreview();
        });
      }
    },
    [flushPendingPreview],
  );

  useEffect(() => {
    return () => {
      if (
        previewRafRef.current !== null &&
        typeof window !== "undefined" &&
        typeof window.cancelAnimationFrame === "function"
      ) {
        window.cancelAnimationFrame(previewRafRef.current);
        previewRafRef.current = null;
      }
      pendingPreviewRef.current = null;
    };
  }, []);

  const [draggingIndex, setDraggingIndex] = useState<number | null>(null);
  const [activeVertexIndex, setActiveVertexIndex] = useState<number | null>(null);
  const [isDraggingPolygon, setIsDraggingPolygon] = useState(false);
  const [zoom, setZoom] = useState(MIN_ZOOM);
  const [panMode, setPanMode] = useState(false);
  const [spacePanHeld, setSpacePanHeld] = useState(false);
  const [isPanning, setIsPanning] = useState(false);
  const [showLabels, setShowLabels] = useState(true);

  useEffect(() => {
    setActiveVertexIndex(null);
  }, [cameraId, selectedZoneId, mode]);

  useEffect(() => {
    if (activeVertexIndex !== null && activeVertexIndex >= draftPolygon.length) {
      setActiveVertexIndex(null);
    }
  }, [activeVertexIndex, draftPolygon.length]);

  useEffect(() => {
    zoomRef.current = zoom;
  }, [zoom]);

  const {
    frameRef,
    containerSize,
    mediaRect,
    resetNaturalSize,
    updateNaturalSizeFromImage,
  } = useContainedMediaRect();

  const activePanMode = zoom > MIN_ZOOM && panMode;
  const effectivePanMode = zoom > MIN_ZOOM && (panMode || spacePanHeld);

  useEffect(() => {
    resetNaturalSize();
  }, [cameraId, resetNaturalSize]);

  useEffect(() => {
    if (blobUrl === null) {
      resetNaturalSize();
    }
  }, [blobUrl, resetNaturalSize]);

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
      const viewX = ((clientX - bounds.left) / bounds.width) * containerSize.width;
      const viewY = ((clientY - bounds.top) / bounds.height) * containerSize.height;
      return pixelToNormalized(viewX, viewY, mediaRect);
    },
    [containerSize.width, containerSize.height, mediaRect],
  );

  const drawingDisabled = mode === "draw" && snapshotOffline;
  const isActivelyDrawing =
    mode === "draw" && !draftClosed && draftPolygon.length > 0;
  const canAddPoint =
    !effectivePanMode &&
    mode === "draw" &&
    !draftClosed &&
    !drawingDisabled &&
    blobUrl !== null;
  const canDragPolygon =
    !effectivePanMode &&
    (mode === "edit" || draftClosed) &&
    draftPolygon.length >= 3;

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent): void => {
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

      if (event.code === "Space" || event.key === " ") {
        if (target && (target.tagName === "BUTTON" || target.tagName === "A")) {
          return;
        }
        if (pointerPosRef.current.inside || zoomRef.current > MIN_ZOOM) {
          event.preventDefault();
          if (zoomRef.current > MIN_ZOOM) {
            setSpacePanHeld(true);
          }
        }
        return;
      }

      if (activeVertexIndex !== null && activeVertexIndex < draftPolygon.length) {
        const step = event.shiftKey ? 0.02 : 0.005;
        let dx = 0;
        let dy = 0;
        switch (event.key) {
          case "ArrowLeft":
            dx = -step;
            break;
          case "ArrowRight":
            dx = step;
            break;
          case "ArrowUp":
            dy = -step;
            break;
          case "ArrowDown":
            dy = step;
            break;
        }
        if (dx !== 0 || dy !== 0) {
          const current = draftPolygon[activeVertexIndex];
          if (current) {
            event.preventDefault();
            onMoveVertex(activeVertexIndex, [
              roundNormalized(current[0] + dx),
              roundNormalized(current[1] + dy),
            ]);
          }
          return;
        }
      }

      if ((event.ctrlKey || event.metaKey) && !event.altKey) {
        const lowerKey = event.key.toLowerCase();
        if (lowerKey === "z" && !event.shiftKey) {
          if (canUndo) {
            event.preventDefault();
            onUndo();
          }
          return;
        }
        if ((lowerKey === "z" && event.shiftKey) || lowerKey === "y") {
          if (canRedo) {
            event.preventDefault();
            onRedo();
          }
          return;
        }
      }

      if (mode !== "draw" || draftClosed) {
        if (event.key === "Escape" && activeVertexIndex !== null) {
          event.preventDefault();
          setActiveVertexIndex(null);
        }
        return;
      }
      if (event.key === "Escape") {
        if (draftPolygon.length > 0) {
          event.preventDefault();
          onClearDraft();
        }
        return;
      }
      if (event.key === "Enter") {
        if (target && (target.tagName === "BUTTON" || target.tagName === "A")) {
          return;
        }
        if (draftPolygon.length >= 3 && !drawingDisabled) {
          event.preventDefault();
          onCloseDraft();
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
  }, [
    activeVertexIndex,
    canRedo,
    canUndo,
    draftPolygon,
    mode,
    draftClosed,
    drawingDisabled,
    onMoveVertex,
    onRedo,
    onUndo,
    onClearDraft,
    onCloseDraft,
  ]);

  const handleViewportPointerDown = (
    event: ReactPointerEvent<HTMLDivElement>,
  ): void => {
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
  };

  const handleViewportPointerMove = (
    event: ReactPointerEvent<HTMLDivElement>,
  ): void => {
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
    viewportEl.scrollLeft = pan.startScrollLeft - (event.clientX - pan.startClientX);
    viewportEl.scrollTop = pan.startScrollTop - (event.clientY - pan.startClientY);
  };

  const handleViewportPointerLeave = (): void => {
    pointerPosRef.current = {
      inside: false,
      offsetX: 0,
      offsetY: 0,
    };
  };

  const handleViewportPointerUp = (
    event: ReactPointerEvent<HTMLDivElement>,
  ): void => {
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
  };

  const handleSvgClick = (event: React.MouseEvent<SVGSVGElement>): void => {
    if (!canAddPoint || draggingIndex !== null || isDraggingPolygon) {
      return;
    }
    const target = event.target as Element | null;
    if (target?.closest('[data-interactive-zone="true"]')) {
      return;
    }
    const pt = clientToNormalized(event.clientX, event.clientY);
    if (pt) {
      onAddDraftPoint(pt);
    }
  };

  const handlePolygonPointerDown = (
    event: ReactPointerEvent<SVGPolygonElement>,
  ): void => {
    if (!canDragPolygon || event.button === 1) {
      return;
    }
    event.stopPropagation();
    const startPoint = clientToNormalized(event.clientX, event.clientY);
    if (!startPoint) {
      return;
    }
    const startPoly = draftPolygon.map((pt): NormalizedPoint => [pt[0], pt[1]]);
    polygonDragRef.current = {
      pointerId: event.pointerId,
      startPoint,
      startPolygon: startPoly,
      lastPolygon: startPoly,
    };
    setIsDraggingPolygon(true);
    if (typeof event.currentTarget.setPointerCapture === "function") {
      try {
        event.currentTarget.setPointerCapture(event.pointerId);
      } catch {
        // Ignore if pointer capture is unsupported.
      }
    }
  };

  const handlePolygonPointerMove = (
    event: ReactPointerEvent<SVGPolygonElement>,
  ): void => {
    const drag = polygonDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) {
      return;
    }
    const currentPoint = clientToNormalized(event.clientX, event.clientY);
    if (!currentPoint) {
      return;
    }
    const dx = currentPoint[0] - drag.startPoint[0];
    const dy = currentPoint[1] - drag.startPoint[1];
    const nextPoly = translatePolygonClamped(drag.startPolygon, dx, dy);
    drag.lastPolygon = nextPoly;
    schedulePreview({ kind: "polygon", polygon: nextPoly });
  };

  const handlePolygonPointerUp = (
    event: ReactPointerEvent<SVGPolygonElement>,
  ): void => {
    const drag = polygonDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) {
      return;
    }
    if (typeof event.currentTarget.releasePointerCapture === "function") {
      try {
        event.currentTarget.releasePointerCapture(event.pointerId);
      } catch {
        // Ignore release errors.
      }
    }
    polygonDragRef.current = null;
    setIsDraggingPolygon(false);
    flushPendingPreview();
    onCommitPolygon?.(drag.startPolygon, drag.lastPolygon);
  };

  const handleVertexPointerDown = (
    index: number,
    event: ReactPointerEvent<SVGCircleElement>,
  ): void => {
    if (effectivePanMode || event.button === 1) {
      return;
    }
    event.stopPropagation();
    if (
      index === 0 &&
      mode === "draw" &&
      !draftClosed &&
      draftPolygon.length >= 3
    ) {
      onCloseDraft();
      return;
    }
    const startPoly = draftPolygon.map((pt): NormalizedPoint => [pt[0], pt[1]]);
    vertexDragRef.current = {
      pointerId: event.pointerId,
      index,
      startPolygon: startPoly,
      lastPolygon: startPoly,
    };
    setActiveVertexIndex(index);
    setDraggingIndex(index);
    if (typeof event.currentTarget.setPointerCapture === "function") {
      try {
        event.currentTarget.setPointerCapture(event.pointerId);
      } catch {
        // Ignore if pointer capture is unsupported.
      }
    }
  };

  const handleVertexPointerMove = (
    index: number,
    event: ReactPointerEvent<SVGCircleElement>,
  ): void => {
    const drag = vertexDragRef.current;
    if (!drag || drag.index !== index || draggingIndex !== index) {
      return;
    }
    const pt = clientToNormalized(event.clientX, event.clientY);
    if (pt) {
      const nextPoly = drag.lastPolygon.map((existing, i) =>
        i === index ? pt : existing,
      );
      drag.lastPolygon = nextPoly;
      schedulePreview({ kind: "vertex", index, point: pt });
    }
  };

  const handleVertexPointerUp = (
    event: ReactPointerEvent<SVGCircleElement>,
  ): void => {
    const drag = vertexDragRef.current;
    if (typeof event.currentTarget.releasePointerCapture === "function") {
      try {
        event.currentTarget.releasePointerCapture(event.pointerId);
      } catch {
        // Ignore release errors.
      }
    }
    vertexDragRef.current = null;
    setDraggingIndex(null);
    flushPendingPreview();
    if (drag) {
      onCommitPolygon?.(drag.startPolygon, drag.lastPolygon);
    }
  };

  const viewWidth = containerSize.width > 0 ? containerSize.width : 640;
  const viewHeight = containerSize.height > 0 ? containerSize.height : 360;
  const activeStroke =
    activeZoneType === "NO_PARKING"
      ? "var(--overlay-noparking-stroke)"
      : "var(--overlay-draft-stroke)";
  const activeFill =
    activeZoneType === "NO_PARKING"
      ? "var(--overlay-noparking-fill)"
      : "var(--overlay-draft-fill)";

  const draftPixelPoints = draftPolygon.map((pt) =>
    normalizedToPixel(pt, mediaRect),
  );
  const draftPointsAttr = draftPixelPoints
    .map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`)
    .join(" ");

  const dimNonActiveZones = mode === "edit" && selectedZoneId !== null;

  return (
    <section className="card card--compact zone-canvas" aria-label="Khung vẽ vùng đa giác">
      <div className="zone-canvas__toolbar">
        <div className="zone-canvas__controls">
          <span className="zone-canvas__mode-pill" data-mode={mode}>
            {mode === "edit" ? "Đang sửa" : "Vẽ mới"}
          </span>

          <div
            className="zone-canvas__segmented"
            role="group"
            aria-label="Lịch sử chỉnh sửa"
          >
            <button
              type="button"
              className="zone-canvas__seg-btn"
              onClick={onUndo}
              disabled={!canUndo}
              aria-label="Hoàn tác"
              title="Hoàn tác (Ctrl+Z)"
            >
              <Undo2 size={14} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="zone-canvas__seg-btn"
              onClick={onRedo}
              disabled={!canRedo}
              aria-label="Làm lại"
              title="Làm lại (Ctrl+Shift+Z / Ctrl+Y)"
            >
              <Redo2 size={14} aria-hidden="true" />
            </button>
          </div>

          {mode === "draw" ? (
            <>
              <button
                type="button"
                className="btn btn--sm zone-canvas__tool-btn"
                onClick={onClearDraft}
                disabled={draftPolygon.length === 0}
              >
                <Trash2 size={13} aria-hidden="true" />
                <span>Xóa nháp</span>
              </button>
              <button
                type="button"
                className="btn btn--sm btn--primary zone-canvas__tool-btn"
                onClick={onCloseDraft}
                disabled={
                  draftClosed || draftPolygon.length < 3 || drawingDisabled
                }
              >
                <CheckSquare size={13} aria-hidden="true" />
                <span>Khép kín vùng</span>
              </button>
            </>
          ) : null}
        </div>

        <div className="zone-canvas__controls">
          <div
            className="zone-canvas__segmented zone-canvas__zoom-group"
            role="group"
            aria-label="Thu phóng ảnh"
          >
            <button
              type="button"
              className="zone-canvas__seg-btn"
              aria-label="Thu nhỏ ảnh"
              title="Thu nhỏ ảnh"
              onClick={() => {
                applyZoom(zoom - BUTTON_ZOOM_STEP);
              }}
              disabled={zoom <= MIN_ZOOM}
            >
              <Minus size={13} aria-hidden="true" />
            </button>
            <span
              className="zone-canvas__zoom-value tabular-nums"
              aria-live="polite"
            >
              {Math.round(zoom * 100)}%
            </span>
            <button
              type="button"
              className="zone-canvas__seg-btn"
              aria-label="Phóng to ảnh"
              title="Phóng to ảnh"
              onClick={() => {
                applyZoom(zoom + BUTTON_ZOOM_STEP);
              }}
              disabled={zoom >= MAX_ZOOM}
            >
              <Plus size={13} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="zone-canvas__seg-btn zone-canvas__seg-btn--text"
              onClick={() => {
                applyZoom(MIN_ZOOM);
              }}
              disabled={zoom <= MIN_ZOOM}
            >
              Vừa khung
            </button>
          </div>

          {zoom > MIN_ZOOM ? (
            <button
              type="button"
              className={`btn btn--sm zone-canvas__tool-btn${activePanMode ? " btn--primary" : ""}`}
              aria-pressed={activePanMode}
              onClick={() => {
                setPanMode((prev) => !prev);
              }}
            >
              <Hand size={13} aria-hidden="true" />
              <span>Kéo ảnh</span>
            </button>
          ) : null}

          <button
            type="button"
            className="btn btn--sm zone-canvas__tool-btn"
            aria-pressed={!showLabels}
            onClick={() => {
              setShowLabels((prev) => !prev);
            }}
          >
            {showLabels ? (
              <EyeOff size={13} aria-hidden="true" />
            ) : (
              <Eye size={13} aria-hidden="true" />
            )}
            <span>{showLabels ? "Ẩn nhãn" : "Hiện nhãn"}</span>
          </button>

          <button
            type="button"
            className="btn btn--sm zone-canvas__tool-btn"
            aria-label={snapshotLoading ? "Đang tải ảnh…" : "Tải lại ảnh"}
            title="Tải lại ảnh"
            onClick={onReloadSnapshot}
            disabled={snapshotLoading}
          >
            <RefreshCw size={13} aria-hidden="true" />
            <span>{snapshotLoading ? "Đang tải…" : "Tải lại"}</span>
          </button>
        </div>
      </div>

      {snapshotOffline ? (
        <div className="alert-banner alert-banner--warning" role="status">
          <AlertTriangle size={16} aria-hidden="true" />
          <span>
            Camera đang ngoại tuyến hoặc chưa có khung hình (503). Đã khóa vẽ
            vùng mới nhưng bạn vẫn có thể xem và chỉnh sửa các vùng hiện có.
          </span>
        </div>
      ) : snapshotError ? (
        <div className="alert-banner alert-banner--error" role="alert">
          <AlertTriangle size={16} aria-hidden="true" />
          <span>{snapshotError}</span>
        </div>
      ) : null}

      <div
        ref={viewportRef}
        className={`zone-canvas__viewport${effectivePanMode ? " zone-canvas__viewport--pan" : ""}${isPanning ? " zone-canvas__viewport--panning" : ""}`}
        data-testid="zone-canvas-viewport"
        onMouseDown={(event) => {
          if (event.button === 1 && zoom > MIN_ZOOM) {
            event.preventDefault();
          }
        }}
        onPointerDown={handleViewportPointerDown}
        onPointerMove={handleViewportPointerMove}
        onPointerLeave={handleViewportPointerLeave}
        onPointerUp={handleViewportPointerUp}
        onPointerCancel={handleViewportPointerUp}
      >
        <div
          className="media-frame zone-canvas__frame"
          ref={frameRef}
          data-testid="zone-canvas-frame"
          style={{ width: `${zoom * 100}%` }}
        >
          {blobUrl ? (
            <img
              src={blobUrl}
              alt="Ảnh tham chiếu camera để thiết kế vùng"
              className="media-frame__img"
              draggable={false}
              onLoad={(event) => {
                updateNaturalSizeFromImage(event.currentTarget);
              }}
            />
          ) : (
            <div className="zone-canvas__placeholder" role="status">
              <p className="zone-canvas__placeholder-title">
                {snapshotLoading
                  ? "Đang tải ảnh tham chiếu từ camera…"
                  : snapshotOffline
                    ? "Chưa có khung hình tham chiếu (Camera mất kết nối)"
                    : "Không có ảnh tham chiếu"}
              </p>
              <p className="zone-canvas__placeholder-desc">
                {snapshotLoading
                  ? "Vui lòng chờ giây lát."
                  : "Các vùng đã lưu vẫn hiển thị phía trên để bạn kiểm tra hoặc chỉnh sửa bằng bảng tọa độ."}
              </p>
            </div>
          )}

          <svg
            ref={svgRef}
            className={`media-frame__overlay${canAddPoint ? " zone-canvas__svg--draw" : ""}`}
            viewBox={`0 0 ${viewWidth} ${viewHeight}`}
            preserveAspectRatio="none"
            role="group"
            aria-label={
              mode === "draw"
                ? "Bản vẽ vùng mới — nhấp để thêm đỉnh"
                : "Bản vẽ chỉnh sửa vùng — kéo đỉnh, kéo cả đa giác hoặc sửa bằng bảng tọa độ"
            }
            onClick={handleSvgClick}
          >
            {zones.map((zone) => {
              const isSelected = zone.zone_id === selectedZoneId;
              if (isSelected && mode === "edit") {
                return null;
              }
              const isNoParking = zone.zone_type === "NO_PARKING";
              const stroke = isNoParking
                ? "var(--overlay-noparking-stroke)"
                : "var(--overlay-empty-stroke)";
              const fill = isNoParking
                ? "var(--overlay-noparking-fill)"
                : "var(--overlay-empty-fill)";
              const pts = zone.polygon
                .map((pt) => {
                  const p = normalizedToPixel(pt, mediaRect);
                  return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
                })
                .join(" ");
              const center = normalizedToPixel(
                polygonCentroid(zone.polygon),
                mediaRect,
              );
              const labelText = isNoParking ? `! ${zone.label}` : zone.label;
              const pillWidth = estimatePillWidth(labelText);

              return (
                <g
                  key={zone.zone_id}
                  className="zone-canvas__zone-group"
                  data-testid={`canvas-zone-${zone.zone_id}`}
                  onClick={(event) => {
                    if (effectivePanMode || isActivelyDrawing) {
                      return;
                    }
                    event.stopPropagation();
                    onSelectZone(zone);
                  }}
                >
                  <polygon
                    points={pts}
                    fill="none"
                    stroke="var(--overlay-outline)"
                    strokeWidth={5}
                    strokeDasharray={isNoParking ? "8 5" : undefined}
                    strokeLinejoin="round"
                    className={
                      dimNonActiveZones
                        ? "zone-canvas__polygon--dimmed"
                        : undefined
                    }
                    data-interactive-zone={isActivelyDrawing ? undefined : "true"}
                  />
                  <polygon
                    points={pts}
                    fill={fill}
                    stroke={stroke}
                    strokeWidth={2.5}
                    strokeDasharray={isNoParking ? "8 5" : undefined}
                    strokeLinejoin="round"
                    className={
                      dimNonActiveZones
                        ? "zone-canvas__polygon--dimmed"
                        : undefined
                    }
                    data-interactive-zone={isActivelyDrawing ? undefined : "true"}
                  />
                  {showLabels ? (
                    <g
                      className={
                        dimNonActiveZones
                          ? "zone-canvas__label-group--dimmed"
                          : undefined
                      }
                      transform={`translate(${center.x.toFixed(1)}, ${center.y.toFixed(1)})`}
                    >
                      <rect
                        x={-pillWidth / 2}
                        y={-8}
                        width={pillWidth}
                        height={16}
                        rx={4}
                        className="zone-canvas__label-bg"
                        stroke={stroke}
                        strokeWidth={1}
                        data-interactive-zone={isActivelyDrawing ? undefined : "true"}
                      />
                      <text
                        x={0}
                        y={3.2}
                        textAnchor="middle"
                        className="zone-canvas__label-text"
                      >
                        {labelText}
                      </text>
                    </g>
                  ) : null}
                </g>
              );
            })}

            {draftPixelPoints.length >= 2 ? (
              draftClosed || mode === "edit" ? (
                <>
                  <polygon
                    points={draftPointsAttr}
                    fill="none"
                    stroke="var(--overlay-outline)"
                    strokeWidth={5.5}
                    strokeDasharray={
                      activeZoneType === "NO_PARKING" ? "8 5" : undefined
                    }
                    strokeLinejoin="round"
                  />
                  <polygon
                    points={draftPointsAttr}
                    fill={activeFill}
                    stroke={activeStroke}
                    strokeWidth={2.5}
                    strokeDasharray={
                      activeZoneType === "NO_PARKING" ? "8 5" : undefined
                    }
                    strokeLinejoin="round"
                    className={
                      canDragPolygon
                        ? isDraggingPolygon
                          ? "zone-canvas__active-polygon--dragging"
                          : "zone-canvas__active-polygon--movable"
                        : undefined
                    }
                    data-interactive-zone="true"
                    data-testid="active-zone-polygon"
                    onPointerDown={handlePolygonPointerDown}
                    onPointerMove={handlePolygonPointerMove}
                    onPointerUp={handlePolygonPointerUp}
                    onPointerCancel={handlePolygonPointerUp}
                  />
                </>
              ) : (
                <>
                  <polyline
                    points={draftPointsAttr}
                    fill="none"
                    stroke="var(--overlay-outline)"
                    strokeWidth={5}
                    strokeLinejoin="round"
                  />
                  <polyline
                    points={draftPointsAttr}
                    fill="none"
                    stroke={activeStroke}
                    strokeWidth={2.5}
                    strokeLinejoin="round"
                  />
                </>
              )
            ) : null}

            {draftPixelPoints.map((pt, index) => {
              const isActiveVertex = activeVertexIndex === index;
              return (
                <g key={index}>
                  <circle
                    cx={pt.x}
                    cy={pt.y}
                    r={12}
                    fill="transparent"
                    stroke="none"
                    role="button"
                    tabIndex={0}
                    aria-label={`Đỉnh ${index + 1}`}
                    aria-pressed={isActiveVertex}
                    className="zone-canvas__handle"
                    data-interactive-zone="true"
                    data-testid={`draft-vertex-${index}`}
                    onFocus={() => {
                      setActiveVertexIndex(index);
                    }}
                    onClick={(event) => {
                      if (effectivePanMode) {
                        return;
                      }
                      event.stopPropagation();
                      setActiveVertexIndex(index);
                      if (
                        index === 0 &&
                        mode === "draw" &&
                        !draftClosed &&
                        draftPolygon.length >= 3
                      ) {
                        onCloseDraft();
                      }
                    }}
                    onPointerDown={(event) => {
                      handleVertexPointerDown(index, event);
                    }}
                    onPointerMove={(event) => {
                      handleVertexPointerMove(index, event);
                    }}
                    onPointerUp={handleVertexPointerUp}
                    onPointerCancel={handleVertexPointerUp}
                  />
                  {isActiveVertex ? (
                    <circle
                      cx={pt.x}
                      cy={pt.y}
                      r={8.5}
                      fill="none"
                      stroke="var(--focus-ring)"
                      strokeWidth={2}
                      pointerEvents="none"
                    />
                  ) : null}
                  <circle
                    cx={pt.x}
                    cy={pt.y}
                    r={5.5}
                    fill="var(--media-bg)"
                    stroke={activeStroke}
                    strokeWidth={2}
                    pointerEvents="none"
                  />
                  <text
                    x={pt.x}
                    y={pt.y + 3}
                    textAnchor="middle"
                    className="zone-canvas__label-text zone-canvas__handle-text"
                  >
                    {index + 1}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>
      </div>

      <p className="field-hint zone-canvas__hint">
        {mode === "edit"
          ? "Kéo đỉnh hoặc cả vùng để chỉnh · Cuộn chuột để thu phóng · Giữ Space + kéo để di chuyển ảnh"
          : draftClosed
            ? "Đã khép kín khung vùng — kéo đỉnh để tinh chỉnh · Cuộn chuột để thu phóng · Giữ Space + kéo để di chuyển ảnh"
            : "Nhấp ảnh để thêm đỉnh (≥ 3) · Cuộn chuột để thu phóng · Giữ Space + kéo để di chuyển ảnh"}
      </p>
    </section>
  );
});
