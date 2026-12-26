import { memo, useEffect, useState } from "react";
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
  showLabels?: boolean;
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
        stroke: "var(--overlay-empty-stroke)",
        fill: "var(--overlay-empty-fill)",
        symbol: "✓",
        statusText: "Trống",
      };
    case "OCCUPIED":
      return {
        stroke: "var(--overlay-occupied-stroke)",
        fill: "var(--overlay-occupied-fill)",
        symbol: "●",
        statusText: "Đã đỗ",
      };
    case "UNKNOWN":
      return {
        stroke: "var(--overlay-unknown-stroke)",
        fill: "var(--overlay-unknown-fill)",
        symbol: "?",
        statusText: "Không xác định",
      };
  }
}

function estimatePillWidth(text: string): number {
  return Math.max(44, Math.round(text.length * 7.2 + 16));
}

interface HoveredTip {
  x: number;
  y: number;
  text: string;
  stroke: string;
}

export const PolygonOverlay = memo(function PolygonOverlay({
  slots,
  noParkingZones = [],
  cameraOffline,
  showLabels = true,
  rect,
  containerSize,
}: PolygonOverlayProps) {
  const [hoveredTip, setHoveredTip] = useState<HoveredTip | null>(null);

  useEffect(() => {
    if (showLabels) {
      setHoveredTip(null);
    }
  }, [showLabels]);

  const viewWidth = containerSize.width > 0 ? containerSize.width : 640;
  const viewHeight = containerSize.height > 0 ? containerSize.height : 360;
  const effectiveRect: PixelRect =
    rect.width > 0 && rect.height > 0
      ? rect
      : { x: 0, y: 0, width: viewWidth, height: viewHeight };

  return (
    <svg
      className="media-frame__overlay polygon-overlay"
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
        const confidenceSuffix =
          effectiveStatus !== "UNKNOWN" && slot.confidence !== null
            ? ` · ${Math.round(slot.confidence * 100)}%`
            : "";
        const datatipText = `${style.symbol} ${slot.label} · ${style.statusText}${confidenceSuffix}`;

        return (
          <g
            key={slot.zone_id}
            data-testid={`slot-overlay-${slot.zone_id}`}
            data-status={effectiveStatus}
          >
            <polygon
              points={points}
              fill="none"
              stroke="var(--overlay-outline)"
              strokeWidth={5}
              strokeLinejoin="round"
            />
            <polygon
              points={points}
              fill={style.fill}
              stroke={style.stroke}
              strokeWidth={2.5}
              strokeLinejoin="round"
              className={!showLabels ? "polygon-overlay__interactive" : undefined}
              onMouseEnter={
                !showLabels
                  ? () => {
                      setHoveredTip({
                        x: center.x,
                        y: center.y,
                        text: datatipText,
                        stroke: style.stroke,
                      });
                    }
                  : undefined
              }
              onMouseLeave={
                !showLabels
                  ? () => {
                      setHoveredTip(null);
                    }
                  : undefined
              }
            />
            {showLabels ? (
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
            ) : null}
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
              stroke="var(--overlay-outline)"
              strokeWidth={5}
              strokeDasharray="8 5"
              strokeLinejoin="round"
            />
            <polygon
              points={points}
              fill="var(--overlay-noparking-fill)"
              stroke="var(--overlay-noparking-stroke)"
              strokeWidth={2.5}
              strokeDasharray="8 5"
              strokeLinejoin="round"
              className={!showLabels ? "polygon-overlay__interactive" : undefined}
              onMouseEnter={
                !showLabels
                  ? () => {
                      setHoveredTip({
                        x: center.x,
                        y: center.y,
                        text: `! ${zone.label} · Vùng cấm đỗ`,
                        stroke: "var(--overlay-noparking-stroke)",
                      });
                    }
                  : undefined
              }
              onMouseLeave={
                !showLabels
                  ? () => {
                      setHoveredTip(null);
                    }
                  : undefined
              }
            />
            {showLabels ? (
              <g transform={`translate(${center.x.toFixed(1)}, ${center.y.toFixed(1)})`}>
                <rect
                  x={-pillWidth / 2}
                  y={-10}
                  width={pillWidth}
                  height={20}
                  rx={5}
                  className="overlay-label-bg"
                  stroke="var(--overlay-noparking-stroke)"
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
            ) : null}
          </g>
        );
      })}
      {!showLabels && hoveredTip
        ? (() => {
            const tipWidth = estimatePillWidth(hoveredTip.text);
            const tipHeight = 22;
            const halfW = tipWidth / 2;
            const clampedX = Math.min(
              Math.max(hoveredTip.x, halfW + 4),
              Math.max(halfW + 4, viewWidth - halfW - 4),
            );
            const clampedY = Math.min(
              Math.max(hoveredTip.y, tipHeight / 2 + 4),
              Math.max(tipHeight / 2 + 4, viewHeight - tipHeight / 2 - 4),
            );
            return (
              <g
                className="polygon-overlay__datatip"
                data-testid="polygon-datatip"
                transform={`translate(${clampedX.toFixed(1)}, ${clampedY.toFixed(1)})`}
                pointerEvents="none"
              >
                <rect
                  x={-halfW}
                  y={-tipHeight / 2}
                  width={tipWidth}
                  height={tipHeight}
                  rx={5}
                  className="overlay-label-bg"
                  stroke={hoveredTip.stroke}
                  strokeWidth={1.25}
                />
                <text
                  x={0}
                  y={4}
                  textAnchor="middle"
                  className="overlay-label-text"
                >
                  {hoveredTip.text}
                </text>
              </g>
            );
          })()
        : null}
    </svg>
  );
});
