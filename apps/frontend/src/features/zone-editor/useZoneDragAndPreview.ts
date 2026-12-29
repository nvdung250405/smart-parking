import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type Dispatch,
  type PointerEvent as ReactPointerEvent,
  type SetStateAction,
} from "react";
import type { NormalizedPoint } from "../../api/types";
import { translatePolygonClamped } from "../../lib/geometry";
import type { ZoneEditorMode } from "./ZoneCanvas";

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

type PendingPreviewUpdate =
  | { kind: "polygon"; polygon: NormalizedPoint[] }
  | { kind: "vertex"; index: number; point: NormalizedPoint };

export interface UseZoneDragAndPreviewOptions {
  cameraId?: string | null | undefined;
  selectedZoneId: string | null;
  mode: ZoneEditorMode;
  draftPolygon: readonly NormalizedPoint[];
  draftClosed: boolean;
  effectivePanMode: boolean;
  canDragPolygon: boolean;
  clientToNormalized: (
    clientX: number,
    clientY: number,
  ) => NormalizedPoint | null;
  onCloseDraft: () => void;
  onMoveVertex: (index: number, point: NormalizedPoint) => void;
  onPreviewVertex?: ((index: number, point: NormalizedPoint) => void) | undefined;
  onPreviewPolygon?: ((nextPolygon: NormalizedPoint[]) => void) | undefined;
  onCommitPolygon?:
    | ((
        before: readonly NormalizedPoint[],
        after: readonly NormalizedPoint[],
      ) => void)
    | undefined;
  onTranslatePolygon: (nextPolygon: NormalizedPoint[]) => void;
}

export interface UseZoneDragAndPreviewResult {
  draggingIndex: number | null;
  activeVertexIndex: number | null;
  setActiveVertexIndex: Dispatch<SetStateAction<number | null>>;
  isDraggingPolygon: boolean;
  handlePolygonPointerDown: (event: ReactPointerEvent<SVGPolygonElement>) => void;
  handlePolygonPointerMove: (event: ReactPointerEvent<SVGPolygonElement>) => void;
  handlePolygonPointerUp: (event: ReactPointerEvent<SVGPolygonElement>) => void;
  handleVertexPointerDown: (
    index: number,
    event: ReactPointerEvent<SVGCircleElement>,
  ) => void;
  handleVertexPointerMove: (
    index: number,
    event: ReactPointerEvent<SVGCircleElement>,
  ) => void;
  handleVertexPointerUp: (event: ReactPointerEvent<SVGCircleElement>) => void;
}

export function useZoneDragAndPreview({
  cameraId,
  selectedZoneId,
  mode,
  draftPolygon,
  draftClosed,
  effectivePanMode,
  canDragPolygon,
  clientToNormalized,
  onCloseDraft,
  onMoveVertex,
  onPreviewVertex,
  onPreviewPolygon,
  onCommitPolygon,
  onTranslatePolygon,
}: UseZoneDragAndPreviewOptions): UseZoneDragAndPreviewResult {
  const polygonDragRef = useRef<PolygonDragState | null>(null);
  const vertexDragRef = useRef<VertexDragState | null>(null);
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

  const [draggingIndex, setDraggingIndex] = useState<number | null>(null);
  const [activeVertexIndex, setActiveVertexIndex] = useState<number | null>(
    null,
  );
  const [isDraggingPolygon, setIsDraggingPolygon] = useState(false);

  const cancelPendingPreview = useCallback((): void => {
    if (previewRafRef.current !== null) {
      if (
        typeof window !== "undefined" &&
        typeof window.cancelAnimationFrame === "function"
      ) {
        window.cancelAnimationFrame(previewRafRef.current);
      }
      previewRafRef.current = null;
    }
    pendingPreviewRef.current = null;
  }, []);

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
      cancelPendingPreview();
    };
  }, [cancelPendingPreview]);

  useEffect(() => {
    cancelPendingPreview();
    polygonDragRef.current = null;
    vertexDragRef.current = null;
    setDraggingIndex(null);
    setIsDraggingPolygon(false);
  }, [cameraId, cancelPendingPreview]);

  useEffect(() => {
    setActiveVertexIndex(null);
  }, [cameraId, selectedZoneId, mode]);

  useEffect(() => {
    if (activeVertexIndex !== null && activeVertexIndex >= draftPolygon.length) {
      setActiveVertexIndex(null);
    }
  }, [activeVertexIndex, draftPolygon.length]);

  const handlePolygonPointerDown = useCallback(
    (event: ReactPointerEvent<SVGPolygonElement>): void => {
      if (!canDragPolygon || event.button === 1) {
        return;
      }
      event.stopPropagation();
      const startPoint = clientToNormalized(event.clientX, event.clientY);
      if (!startPoint) {
        return;
      }
      const startPoly = draftPolygon.map(
        (pt): NormalizedPoint => [pt[0], pt[1]],
      );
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
    },
    [canDragPolygon, clientToNormalized, draftPolygon],
  );

  const handlePolygonPointerMove = useCallback(
    (event: ReactPointerEvent<SVGPolygonElement>): void => {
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
    },
    [clientToNormalized, schedulePreview],
  );

  const handlePolygonPointerUp = useCallback(
    (event: ReactPointerEvent<SVGPolygonElement>): void => {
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
    },
    [flushPendingPreview, onCommitPolygon],
  );

  const handleVertexPointerDown = useCallback(
    (index: number, event: ReactPointerEvent<SVGCircleElement>): void => {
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
      const startPoly = draftPolygon.map(
        (pt): NormalizedPoint => [pt[0], pt[1]],
      );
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
    },
    [effectivePanMode, mode, draftClosed, draftPolygon, onCloseDraft],
  );

  const handleVertexPointerMove = useCallback(
    (index: number, event: ReactPointerEvent<SVGCircleElement>): void => {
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
    },
    [draggingIndex, clientToNormalized, schedulePreview],
  );

  const handleVertexPointerUp = useCallback(
    (event: ReactPointerEvent<SVGCircleElement>): void => {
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
    },
    [flushPendingPreview, onCommitPolygon],
  );

  return {
    draggingIndex,
    activeVertexIndex,
    setActiveVertexIndex,
    isDraggingPolygon,
    handlePolygonPointerDown,
    handlePolygonPointerMove,
    handlePolygonPointerUp,
    handleVertexPointerDown,
    handleVertexPointerMove,
    handleVertexPointerUp,
  };
}
