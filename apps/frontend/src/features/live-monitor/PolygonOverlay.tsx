import type {
  SlotStatus,
  SlotStatusDetail,
  ZoneResponse,
} from "../../api/types";
import {
  normalizedToPixel,
  polygonCentroid,
  type PixelRect,
  type Size2D,
} from "../../lib/geometry";

export interface PolygonOverlayProps {
  slots: readonly SlotStatusDetail[];
  noParkingZones?: readonly ZoneResponse[];
  cameraOffline: boolean;
  rect: PixelRect;
  containerSize: Size2D;
}

interface SlotStyle {
  stroke: string;
  fill: string;
  symbol: string;
  statusText: string;
}

function getSlotStyle(status: SlotStatus): SlotStyle {
  switch (status) {
    case "EMPTY":
      return {
        stroke: "#22c55e",
        fill: "rgba(34, 197, 94, 0.22)",
        symbol: "✓",
        statusText: "Trống",
      };
    case "OCCUPIED":
      return {
        stroke: "#ef4444",
        fill: "rgba(239, 68, 68, 0.24)",
        symbol: "●",
        statusText: "Đã đỗ",
      };
    case "UNKNOWN":
      return {
        stroke: "#94a3b8",
        fill: "rgba(100, 116, 139, 0.26)",
        symbol: "?",
        statusText: "Không xác định",
      };
  }
}

function estimatePillWidth(text: string): number {
  return Math.max(44, Math.round(text.length * 7.2 + 16));
}

export function PolygonOverlay({
  slots,
  noParkingZones = [],
  cameraOffline,
  rect,
  containerSize,
}: PolygonOverlayProps) {
  const viewWidth = containerSize.width > 0 ? containerSize.width : 640;
  const viewHeight = containerSize.height > 0 ? containerSize.height : 360;
  const effectiveRect: PixelRect =
    rect.width > 0 && rect.height > 0
      ? rect
      : { x: 0, y: 0, width: viewWidth, height: viewHeight };

  return (
    <svg
      className="media-frame__overlay"
      viewBox={`0 0 ${viewWidth} ${viewHeight}`}
      preserveAspectRatio="none"
      role="img"
      aria-label="Lớp phủ đa giác các vùng đỗ xe"
    >
      {slots.map((slot) => {
        const effectiveStatus: SlotStatus = cameraOffline
          ? "UNKNOWN"
          : slot.status;
        const style = getSlotStyle(effectiveStatus);
        const points = slot.polygon
          .map((pt) => {
            const p = normalizedToPixel(pt, effectiveRect);
            return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
          })
          .join(" ");
        const center = normalizedToPixel(
          polygonCentroid(slot.polygon),
          effectiveRect,
        );
        const primaryText = `${style.symbol} ${slot.label}`;
        const showSublabel = effectiveStatus === "UNKNOWN";
        const pillWidth = Math.max(
          estimatePillWidth(primaryText),
          showSublabel ? estimatePillWidth(style.statusText) : 0,
        );
        const pillHeight = showSublabel ? 32 : 20;

        return (
          <g
            key={slot.zone_id}
            data-testid={`slot-overlay-${slot.zone_id}`}
            data-status={effectiveStatus}
          >
            <polygon
              points={points}
              fill="none"
              stroke="rgba(15, 23, 42, 0.9)"
              strokeWidth={5}
              strokeLinejoin="round"
            />
            <polygon
              points={points}
              fill={style.fill}
              stroke={style.stroke}
              strokeWidth={2.5}
              strokeLinejoin="round"
            />
            <g transform={`translate(${center.x.toFixed(1)}, ${center.y.toFixed(1)})`}>
              <rect
                x={-pillWidth / 2}
                y={-pillHeight / 2}
                width={pillWidth}
                height={pillHeight}
                rx={5}
                className="overlay-label-bg"
                stroke={style.stroke}
                strokeWidth={1}
              />
              <text
                x={0}
                y={showSublabel ? -3 : 4}
                textAnchor="middle"
                className="overlay-label-text"
              >
                {primaryText}
              </text>
              {showSublabel ? (
                <text
                  x={0}
                  y={10}
                  textAnchor="middle"
                  className="overlay-sublabel-text"
                >
                  {style.statusText}
                </text>
              ) : null}
            </g>
          </g>
        );
      })}

      {noParkingZones.map((zone) => {
        const points = zone.polygon
          .map((pt) => {
            const p = normalizedToPixel(pt, effectiveRect);
            return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
          })
          .join(" ");
        const center = normalizedToPixel(
          polygonCentroid(zone.polygon),
          effectiveRect,
        );
        const labelText = `! ${zone.label}`;
        const pillWidth = estimatePillWidth(labelText);

        return (
          <g
            key={zone.zone_id}
            data-testid={`noparking-overlay-${zone.zone_id}`}
          >
            <polygon
              points={points}
              fill="none"
              stroke="rgba(15, 23, 42, 0.9)"
              strokeWidth={5}
              strokeDasharray="8 5"
              strokeLinejoin="round"
            />
            <polygon
              points={points}
              fill="rgba(245, 158, 11, 0.2)"
              stroke="#f59e0b"
              strokeWidth={2.5}
              strokeDasharray="8 5"
              strokeLinejoin="round"
            />
            <g transform={`translate(${center.x.toFixed(1)}, ${center.y.toFixed(1)})`}>
              <rect
                x={-pillWidth / 2}
                y={-10}
                width={pillWidth}
                height={20}
                rx={5}
                className="overlay-label-bg"
                stroke="#f59e0b"
                strokeWidth={1}
              />
              <text
                x={0}
                y={4}
                textAnchor="middle"
                className="overlay-label-text"
              >
                {labelText}
              </text>
            </g>
          </g>
        );
      })}
    </svg>
  );
}
