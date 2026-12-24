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
  type Size2D,
} from "../../lib/geometry";

export type ZoneEditorMode = "draw" | "edit";

export interface ZoneCanvasProps {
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
  onReloadSnapshot: () => void;
}

function estimatePillWidth(text: string): number {
  return Math.max(46, Math.round(text.length * 7.2 + 16));
}

export function ZoneCanvas({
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
  onReloadSnapshot,
}: ZoneCanvasProps) {
  const frameRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [draggingIndex, setDraggingIndex] = useState<number | null>(null);
  const [containerSize, setContainerSize] = useState<Size2D>({
    width: 640,
    height: 360,
  });
  const [naturalSize, setNaturalSize] = useState<Size2D>({
    width: 0,
    height: 0,
  });

  useEffect(() => {
    setNaturalSize({ width: 0, height: 0 });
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
  const canAddPoint = mode === "draw" && !draftClosed && !drawingDisabled && blobUrl !== null;

  const handleSvgClick = (event: React.MouseEvent<SVGSVGElement>): void => {
    if (!canAddPoint || draggingIndex !== null) {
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

  const handleVertexPointerDown = (
    index: number,
    event: ReactPointerEvent<SVGCircleElement>,
  ): void => {
    event.stopPropagation();
    setDraggingIndex(index);
    if (typeof event.currentTarget.setPointerCapture === "function") {
      try {
        event.currentTarget.setPointerCapture(event.pointerId);
      } catch {
        // Ignore if pointer capture is unsupported in the current environment.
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
  const activeStroke = activeZoneType === "NO_PARKING" ? "#f59e0b" : "#38bdf8";
  const activeFill =
    activeZoneType === "NO_PARKING"
      ? "rgba(245, 158, 11, 0.24)"
      : "rgba(56, 189, 248, 0.22)";

  const draftPixelPoints = draftPolygon.map((pt) =>
    normalizedToPixel(pt, mediaRect),
  );
  const draftPointsAttr = draftPixelPoints
    .map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`)
    .join(" ");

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

        <button
          type="button"
          className="btn btn--sm"
          onClick={onReloadSnapshot}
          disabled={snapshotLoading}
        >
          {snapshotLoading ? "Đang tải ảnh…" : "Tải lại ảnh"}
        </button>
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

      <div className="media-frame zone-canvas__frame" ref={frameRef}>
        {blobUrl ? (
          <img
            src={blobUrl}
            alt="Ảnh tham chiếu camera để thiết kế vùng"
            className="media-frame__img"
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
              : "Bản vẽ chỉnh sửa vùng — kéo đỉnh hoặc sửa bằng bảng tọa độ"
          }
          onClick={handleSvgClick}
        >
          {zones.map((zone) => {
            const isSelected = zone.zone_id === selectedZoneId;
            if (isSelected && mode === "edit") {
              return null;
            }
            const isNoParking = zone.zone_type === "NO_PARKING";
            const stroke = isNoParking ? "#f59e0b" : "#22c55e";
            const fill = isNoParking
              ? "rgba(245, 158, 11, 0.18)"
              : "rgba(34, 197, 94, 0.18)";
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
                  event.stopPropagation();
                  onSelectZone(zone);
                }}
              >
                <polygon
                  points={pts}
                  fill="none"
                  stroke="rgba(15, 23, 42, 0.9)"
                  strokeWidth={5}
                  strokeDasharray={isNoParking ? "8 5" : undefined}
                  strokeLinejoin="round"
                  data-interactive-zone="true"
                />
                <polygon
                  points={pts}
                  fill={fill}
                  stroke={stroke}
                  strokeWidth={2.5}
                  strokeDasharray={isNoParking ? "8 5" : undefined}
                  strokeLinejoin="round"
                  data-interactive-zone="true"
                />
                <g
                  transform={`translate(${center.x.toFixed(1)}, ${center.y.toFixed(1)})`}
                >
                  <rect
                    x={-pillWidth / 2}
                    y={-10}
                    width={pillWidth}
                    height={20}
                    rx={5}
                    className="zone-canvas__label-bg"
                    stroke={stroke}
                    strokeWidth={1}
                    data-interactive-zone="true"
                  />
                  <text
                    x={0}
                    y={4}
                    textAnchor="middle"
                    className="zone-canvas__label-text"
                  >
                    {labelText}
                  </text>
                </g>
              </g>
            );
          })}

          {draftPixelPoints.length >= 2 ? (
            draftClosed || mode === "edit" ? (
              <>
                <polygon
                  points={draftPointsAttr}
                  fill="none"
                  stroke="rgba(15, 23, 42, 0.92)"
                  strokeWidth={5.5}
                  strokeDasharray={activeZoneType === "NO_PARKING" ? "8 5" : undefined}
                  strokeLinejoin="round"
                />
                <polygon
                  points={draftPointsAttr}
                  fill={activeFill}
                  stroke={activeStroke}
                  strokeWidth={2.5}
                  strokeDasharray={activeZoneType === "NO_PARKING" ? "8 5" : undefined}
                  strokeLinejoin="round"
                />
              </>
            ) : (
              <>
                <polyline
                  points={draftPointsAttr}
                  fill="none"
                  stroke="rgba(15, 23, 42, 0.92)"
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
                fill="#0f172a"
                stroke={activeStroke}
                strokeWidth={2.5}
                className="zone-canvas__handle"
                data-interactive-zone="true"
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
                className="zone-canvas__label-text"
                style={{ fontSize: "9px" }}
              >
                {index + 1}
              </text>
            </g>
          ))}
        </svg>
      </div>

      <p className="field-hint" style={{ margin: 0 }}>
        {mode === "edit"
          ? "Chế độ chỉnh sửa: kéo trực tiếp các đỉnh trên ảnh hoặc điều chỉnh chính xác bằng bảng tọa độ (hỗ trợ bàn phím, không cần kéo thả)."
          : draftClosed
            ? "Đã đóng đa giác. Bạn có thể kéo các đỉnh để tinh chỉnh hoặc nhập tọa độ chính xác bên phải rồi nhấn Lưu vùng."
            : "Chế độ vẽ mới: nhấp vào ảnh tham chiếu để thêm đỉnh (tối thiểu 3 đỉnh), sau đó nhấn \"Đóng đa giác\" hoặc nhập trực tiếp tọa độ bên phải."}
      </p>
    </section>
  );
}
