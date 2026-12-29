import { AlertTriangle } from "lucide-react";
import { memo, useCallback, useEffect, useState } from "react";
import type {
  NormalizedPoint,
  ZoneResponse,
  ZoneType,
} from "../../api/types";
import { useContainedMediaRect } from "../../hooks/useContainedMediaRect";
import {
  normalizedToPixel,
  polygonCentroid,
  roundNormalized,
} from "../../lib/geometry";
import { MAX_ZOOM, MIN_ZOOM, useCanvasViewport } from "./useCanvasViewport";
import { useZoneDragAndPreview } from "./useZoneDragAndPreview";
import { ZoneCanvasToolbar } from "./ZoneCanvasToolbar";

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

function estimatePillWidth(text: string): number {
  return Math.max(36, Math.round(text.length * 6.2 + 12));
}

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
  const [showLabels, setShowLabels] = useState(true);

  const {
    frameRef,
    containerSize,
    mediaRect,
    resetNaturalSize,
    updateNaturalSizeFromImage,
  } = useContainedMediaRect();

  useEffect(() => {
    resetNaturalSize();
  }, [cameraId, resetNaturalSize]);

  useEffect(() => {
    if (blobUrl === null) {
      resetNaturalSize();
    }
  }, [blobUrl, resetNaturalSize]);

  const {
    viewportRef,
    svgRef,
    zoom,
    activePanMode,
    effectivePanMode,
    isPanning,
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
  } = useCanvasViewport({
    cameraId,
    frameRef,
    containerSize,
    mediaRect,
  });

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

  const {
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
  } = useZoneDragAndPreview({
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
  });

  const handleToggleLabels = useCallback(() => {
    setShowLabels((prev) => !prev);
  }, []);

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

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [
    activeVertexIndex,
    setActiveVertexIndex,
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
      <ZoneCanvasToolbar
        mode={mode}
        canUndo={canUndo}
        canRedo={canRedo}
        draftPointCount={draftPolygon.length}
        draftClosed={draftClosed}
        drawingDisabled={drawingDisabled}
        zoom={zoom}
        minZoom={MIN_ZOOM}
        maxZoom={MAX_ZOOM}
        activePanMode={activePanMode}
        showLabels={showLabels}
        snapshotLoading={snapshotLoading}
        onUndo={onUndo}
        onRedo={onRedo}
        onClearDraft={onClearDraft}
        onCloseDraft={onCloseDraft}
        onZoomIn={zoomIn}
        onZoomOut={zoomOut}
        onResetZoom={resetZoom}
        onTogglePanMode={togglePanMode}
        onToggleLabels={handleToggleLabels}
        onReloadSnapshot={onReloadSnapshot}
      />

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
        onMouseDown={handleViewportMouseDown}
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
