import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import type {
  NormalizedPoint,
  ZoneResponse,
  ZoneType,
} from "../../api/types";
import {
  computeContainedMediaRect,
  normalizedToPixel,
  pixelToNormalized,
  polygonCentroid,
  translatePolygonClamped,
  type Size2D,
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
  onSelectZone: (zone: ZoneResponse) => void;
  onAddDraftPoint: (point: NormalizedPoint) => void;
  onUndoDraftPoint: () => void;
  onClearDraft: () => void;
  onCloseDraft: () => void;
  onMoveVertex: (index: number, point: NormalizedPoint) => void;
  onTranslatePolygon: (nextPolygon: NormalizedPoint[]) => void;
  onReloadSnapshot: () => void;
}

interface PolygonDragState {
  pointerId: number;
  startPoint: NormalizedPoint;
  startPolygon: readonly NormalizedPoint[];
}

interface PanDragState {
  pointerId: number;
  startClientX: number;
  startClientY: number;
  startScrollLeft: number;
  startScrollTop: number;
}

const MIN_ZOOM = 1;
const MAX_ZOOM = 4;
const ZOOM_STEP = 0.5;

function clampZoom(value: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round(value * 10) / 10));
}

function estimatePillWidth(text: string): number {
  return Math.max(36, Math.round(text.length * 6.2 + 12));
}

export function ZoneCanvas({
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
  onSelectZone,
  onAddDraftPoint,
  onUndoDraftPoint,
  onClearDraft,
  onCloseDraft,
  onMoveVertex,
  onTranslatePolygon,
  onReloadSnapshot,
}: ZoneCanvasProps) {
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const frameRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const polygonDragRef = useRef<PolygonDragState | null>(null);
  const panDragRef = useRef<PanDragState | null>(null);
  const zoomRef = useRef(MIN_ZOOM);

  const [draggingIndex, setDraggingIndex] = useState<number | null>(null);
  const [isDraggingPolygon, setIsDraggingPolygon] = useState(false);
  const [zoom, setZoom] = useState(MIN_ZOOM);
  zoomRef.current = zoom;
  const [panMode, setPanMode] = useState(false);
  const [isPanning, setIsPanning] = useState(false);
  const [showLabels, setShowLabels] = useState(true);
  const [containerSize, setContainerSize] = useState<Size2D>({
    width: 640,
    height: 360,
  });
  const [naturalSize, setNaturalSize] = useState<Size2D>({
    width: 0,
    height: 0,
  });

  const activePanMode = zoom > MIN_ZOOM && panMode;

  useEffect(() => {
    setNaturalSize({ width: 0, height: 0 });
  }, [cameraId]);

  useEffect(() => {
    if (blobUrl === null) {
      setNaturalSize({ width: 0, height: 0 });
    }
  }, [blobUrl]);

  useEffect(() => {
    const frameEl = frameRef.current;
    if (!frameEl) {
      return;
    }

    const updateSize = (): void => {
      const rect = frameEl.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        setContainerSize({ width: rect.width, height: rect.height });
      }
    };

    updateSize();

    if (typeof ResizeObserver === "function") {
      const observer = new ResizeObserver((entries) => {
        const entry = entries[0];
        if (!entry) {
          return;
        }
        const { width, height } = entry.contentRect;
        if (width > 0 && height > 0) {
          setContainerSize({ width, height });
        }
      });
      observer.observe(frameEl);
      return () => {
        observer.disconnect();
      };
    }

    window.addEventListener("resize", updateSize);
    return () => {
      window.removeEventListener("resize", updateSize);
    };
  }, []);

  const applyZoom = useCallback((nextValue: number) => {
    const clamped = clampZoom(nextValue);
    zoomRef.current = clamped;
    setZoom(clamped);
    if (clamped <= MIN_ZOOM) {
      setPanMode(false);
      setIsPanning(false);
      panDragRef.current = null;
      const viewportEl = viewportRef.current;
      if (viewportEl) {
        viewportEl.scrollLeft = 0;
        viewportEl.scrollTop = 0;
      }
    }
  }, []);

  useEffect(() => {
    applyZoom(MIN_ZOOM);
  }, [cameraId, applyZoom]);

  useEffect(() => {
    const viewportEl = viewportRef.current;
    if (!viewportEl) {
      return;
    }

    const handleWheel = (event: WheelEvent): void => {
      if (!event.ctrlKey) {
        return;
      }
      event.preventDefault();
      const delta = event.deltaY < 0 ? ZOOM_STEP : -ZOOM_STEP;
      applyZoom(zoomRef.current + delta);
    };

    viewportEl.addEventListener("wheel", handleWheel, { passive: false });
    return () => {
      viewportEl.removeEventListener("wheel", handleWheel);
    };
  }, [applyZoom]);

  const mediaRect = useMemo(
    () => computeContainedMediaRect(containerSize, naturalSize),
    [containerSize, naturalSize],
  );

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
    !activePanMode &&
    mode === "draw" &&
    !draftClosed &&
    !drawingDisabled &&
    blobUrl !== null;
  const canDragPolygon =
    !activePanMode &&
    (mode === "edit" || draftClosed) &&
    draftPolygon.length >= 3;

  useEffect(() => {
    if (mode !== "draw" || draftClosed) {
      return;
    }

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
      if (
        (event.ctrlKey || event.metaKey) &&
        !event.shiftKey &&
        !event.altKey &&
        event.key.toLowerCase() === "z"
      ) {
        if (draftPolygon.length > 0) {
          event.preventDefault();
          onUndoDraftPoint();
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

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [
    mode,
    draftClosed,
    draftPolygon.length,
    drawingDisabled,
    onUndoDraftPoint,
    onClearDraft,
    onCloseDraft,
  ]);

  const handleViewportPointerDown = (
    event: ReactPointerEvent<HTMLDivElement>,
  ): void => {
    if (!activePanMode) {
      return;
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
    const pan = panDragRef.current;
    const viewportEl = viewportRef.current;
    if (!pan || pan.pointerId !== event.pointerId || !viewportEl) {
      return;
    }
    viewportEl.scrollLeft = pan.startScrollLeft - (event.clientX - pan.startClientX);
    viewportEl.scrollTop = pan.startScrollTop - (event.clientY - pan.startClientY);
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
    if (target?.getAttribute("data-interactive-zone") === "true") {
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
    if (!canDragPolygon) {
      return;
    }
    event.stopPropagation();
    const startPoint = clientToNormalized(event.clientX, event.clientY);
    if (!startPoint) {
      return;
    }
    polygonDragRef.current = {
      pointerId: event.pointerId,
      startPoint,
      startPolygon: draftPolygon.map((pt): NormalizedPoint => [pt[0], pt[1]]),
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
    onTranslatePolygon(translatePolygonClamped(drag.startPolygon, dx, dy));
  };

  const handlePolygonPointerUp = (
    event: ReactPointerEvent<SVGPolygonElement>,
  ): void => {
    if (polygonDragRef.current?.pointerId !== event.pointerId) {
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
  };

  const handleVertexPointerDown = (
    index: number,
    event: ReactPointerEvent<SVGCircleElement>,
  ): void => {
    if (activePanMode) {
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
    if (draggingIndex !== index) {
      return;
    }
    const pt = clientToNormalized(event.clientX, event.clientY);
    if (pt) {
      onMoveVertex(index, pt);
    }
  };

  const handleVertexPointerUp = (
    event: ReactPointerEvent<SVGCircleElement>,
  ): void => {
    if (typeof event.currentTarget.releasePointerCapture === "function") {
      try {
        event.currentTarget.releasePointerCapture(event.pointerId);
      } catch {
        // Ignore release errors.
      }
    }
    setDraggingIndex(null);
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

  const dimNonActiveLabels = mode === "edit" && selectedZoneId !== null;

  return (
    <section className="card zone-canvas" aria-label="Khung vẽ vùng đa giác">
      <div className="zone-canvas__toolbar">
        <div className="zone-canvas__controls">
          <button
            type="button"
            className="btn btn--sm"
            onClick={onUndoDraftPoint}
            disabled={draftPolygon.length === 0 || draftClosed || mode === "edit"}
          >
            Hoàn tác đỉnh
          </button>
          <button
            type="button"
            className="btn btn--sm"
            onClick={onClearDraft}
            disabled={draftPolygon.length === 0 || mode === "edit"}
          >
            Xóa nháp
          </button>
          <button
            type="button"
            className="btn btn--sm btn--primary"
            onClick={onCloseDraft}
            disabled={
              mode === "edit" ||
              draftClosed ||
              draftPolygon.length < 3 ||
              drawingDisabled
            }
          >
            Đóng đa giác
          </button>
        </div>

        <div className="zone-canvas__controls">
          <div className="zone-canvas__zoom-group" role="group" aria-label="Thu phóng ảnh">
            <button
              type="button"
              className="btn btn--sm"
              aria-label="Thu nhỏ ảnh"
              onClick={() => {
                applyZoom(zoom - ZOOM_STEP);
              }}
              disabled={zoom <= MIN_ZOOM}
            >
              −
            </button>
            <span className="zone-canvas__zoom-value" aria-live="polite">
              {Math.round(zoom * 100)}%
            </span>
            <button
              type="button"
              className="btn btn--sm"
              aria-label="Phóng to ảnh"
              onClick={() => {
                applyZoom(zoom + ZOOM_STEP);
              }}
              disabled={zoom >= MAX_ZOOM}
            >
              +
            </button>
            <button
              type="button"
              className="btn btn--sm"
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
              className={`btn btn--sm${activePanMode ? " btn--primary" : ""}`}
              aria-pressed={activePanMode}
              onClick={() => {
                setPanMode((prev) => !prev);
              }}
            >
              Kéo ảnh
            </button>
          ) : null}

          <button
            type="button"
            className="btn btn--sm"
            aria-pressed={!showLabels}
            onClick={() => {
              setShowLabels((prev) => !prev);
            }}
          >
            {showLabels ? "Ẩn nhãn" : "Hiện nhãn"}
          </button>

          <button
            type="button"
            className="btn btn--sm"
            onClick={onReloadSnapshot}
            disabled={snapshotLoading}
          >
            {snapshotLoading ? "Đang tải ảnh…" : "Tải lại ảnh"}
          </button>
        </div>
      </div>

      {snapshotOffline ? (
        <div className="alert-banner alert-banner--warning" role="status">
          ! Camera đang ngoại tuyến hoặc chưa có khung hình (503). Đã khóa vẽ
          vùng mới nhưng bạn vẫn có thể xem và chỉnh sửa các vùng hiện có.
        </div>
      ) : snapshotError ? (
        <div className="alert-banner alert-banner--error" role="alert">
          ! {snapshotError}
        </div>
      ) : null}

      <div
        ref={viewportRef}
        className={`zone-canvas__viewport${activePanMode ? " zone-canvas__viewport--pan" : ""}${isPanning ? " zone-canvas__viewport--panning" : ""}`}
        onPointerDown={handleViewportPointerDown}
        onPointerMove={handleViewportPointerMove}
        onPointerUp={handleViewportPointerUp}
        onPointerCancel={handleViewportPointerUp}
      >
        <div
          className="media-frame zone-canvas__frame"
          ref={frameRef}
          style={{ width: `${zoom * 100}%` }}
        >
          {blobUrl ? (
            <img
              src={blobUrl}
              alt="Ảnh tham chiếu camera để thiết kế vùng"
              className="media-frame__img"
              draggable={false}
              onLoad={(event) => {
                const target = event.currentTarget;
                if (target.naturalWidth > 0 && target.naturalHeight > 0) {
                  setNaturalSize({
                    width: target.naturalWidth,
                    height: target.naturalHeight,
                  });
                }
              }}
            />
          ) : (
            <div className="zone-canvas__placeholder" role="status">
              <p className="zone-canvas__placeholder-title">
                {snapshotLoading
                  ? "Đang tải ảnh tham chiếu từ camera…"
                  : snapshotOffline
                    ? "Chưa có khung hình tham chiếu (Camera OFFLINE)"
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
            role="img"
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
                    if (activePanMode || isActivelyDrawing) {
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
                    data-interactive-zone={isActivelyDrawing ? undefined : "true"}
                  />
                  <polygon
                    points={pts}
                    fill={fill}
                    stroke={stroke}
                    strokeWidth={2.5}
                    strokeDasharray={isNoParking ? "8 5" : undefined}
                    strokeLinejoin="round"
                    data-interactive-zone={isActivelyDrawing ? undefined : "true"}
                  />
                  {showLabels ? (
                    <g
                      className={
                        dimNonActiveLabels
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

            {draftPixelPoints.map((pt, index) => (
              <g key={index}>
                <circle
                  cx={pt.x}
                  cy={pt.y}
                  r={7}
                  fill="var(--media-bg)"
                  stroke={activeStroke}
                  strokeWidth={2.5}
                  className="zone-canvas__handle"
                  data-interactive-zone="true"
                  data-testid={`draft-vertex-${index}`}
                  onClick={(event) => {
                    if (activePanMode) {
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
                <text
                  x={pt.x}
                  y={pt.y + 3.5}
                  textAnchor="middle"
                  className="zone-canvas__label-text zone-canvas__handle-text"
                >
                  {index + 1}
                </text>
              </g>
            ))}
          </svg>
        </div>
      </div>

      <p className="field-hint zone-canvas__hint">
        {mode === "edit"
          ? "Chế độ chỉnh sửa: kéo đỉnh, kéo cả đa giác, dùng Ctrl + cuộn chuột hoặc nút thu phóng, hoặc tinh chỉnh bằng bảng tọa độ."
          : draftClosed
            ? "Đã đóng đa giác. Bạn có thể kéo các đỉnh hoặc kéo cả vùng để tinh chỉnh rồi nhấn Lưu vùng."
            : "Chế độ vẽ mới: nhấp vào ảnh tham chiếu để thêm đỉnh (tối thiểu 3 đỉnh), sau đó nhấn \"Đóng đa giác\" hoặc nhập trực tiếp tọa độ bên phải."}
      </p>
    </section>
  );
}
