import { memo, useEffect, useMemo, useState } from "react";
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
  statusFilter?: SlotStatus | null | undefined;
  highlightedSlotId?: string | null | undefined;
  externalSpotlightActive?: boolean | undefined;
  rect: PixelRect;
  containerSize: Size2D;
}

interface SlotStyle {
  stroke: string;
  fill: string;
  symbol: string;
  statusText: string;
}

interface PreparedSlotGeometry {
  slot: SlotStatusDetail;
  effectiveStatus: SlotStatus;
  style: SlotStyle;
  points: string;
  center: { x: number; y: number };
  primaryText: string;
  showSublabel: boolean;
  pillWidth: number;
  pillHeight: number;
  datatipText: string;
}

interface PreparedNoParkingGeometry {
  zone: ZoneResponse;
  points: string;
  center: { x: number; y: number };
  labelText: string;
  pillWidth: number;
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
  statusFilter = null,
  highlightedSlotId = null,
  externalSpotlightActive = false,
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
  const effectiveRect = useMemo<PixelRect>(
    () =>
      rect.width > 0 && rect.height > 0
        ? { x: rect.x, y: rect.y, width: rect.width, height: rect.height }
        : { x: 0, y: 0, width: viewWidth, height: viewHeight },
    [rect.x, rect.y, rect.width, rect.height, viewWidth, viewHeight],
  );

  const preparedSlots = useMemo<PreparedSlotGeometry[]>(
    () =>
      slots.map((slot) => {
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
        return {
          slot,
          effectiveStatus,
          style,
          points,
          center,
          primaryText,
          showSublabel,
          pillWidth,
          pillHeight,
          datatipText,
        };
      }),
    [slots, cameraOffline, effectiveRect],
  );

  const preparedNoParkingZones = useMemo<PreparedNoParkingGeometry[]>(
    () =>
      noParkingZones.map((zone) => {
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
        return {
          zone,
          points,
          center,
          labelText,
          pillWidth,
        };
      }),
    [noParkingZones, effectiveRect],
  );

  const hasFocusMode =
    externalSpotlightActive ||
    highlightedSlotId !== null ||
    statusFilter !== null;

  return (
    <svg
      className="media-frame__overlay polygon-overlay"
      viewBox={`0 0 ${viewWidth} ${viewHeight}`}
      preserveAspectRatio="none"
      role="img"
      aria-label="Lớp phủ đa giác các vùng đỗ xe"
    >
      {preparedSlots.map(
        ({
          slot,
          effectiveStatus,
          style,
          points,
          center,
          primaryText,
          showSublabel,
          pillWidth,
          pillHeight,
          datatipText,
        }) => {
          const isSpotlight =
            highlightedSlotId !== null && slot.zone_id === highlightedSlotId;
          const isMatched = externalSpotlightActive
            ? false
            : highlightedSlotId !== null
              ? isSpotlight
              : statusFilter !== null
                ? effectiveStatus === statusFilter
                : true;
          const isDimmed = hasFocusMode && !isMatched;
          const isEmphasized = hasFocusMode && isMatched;
          const shouldShowLabel = showLabels ? !isDimmed : isEmphasized;
          const enableHoverTip = !showLabels && !isEmphasized && !isDimmed;

          return (
            <g
              key={slot.zone_id}
              data-testid={`slot-overlay-${slot.zone_id}`}
              data-status={effectiveStatus}
              data-spotlight={isSpotlight ? "true" : undefined}
              data-dimmed={isDimmed ? "true" : undefined}
              className={isDimmed ? "polygon-overlay__dimmed" : undefined}
            >
              {isSpotlight ? (
                <polygon
                  points={points}
                  fill="none"
                  stroke={style.stroke}
                  strokeWidth={7}
                  strokeLinejoin="round"
                  className="polygon-overlay__spotlight-ring"
                  pointerEvents="none"
                />
              ) : null}
              <polygon
                points={points}
                fill="none"
                stroke="var(--overlay-outline)"
                strokeWidth={isEmphasized ? 6 : 5}
                strokeLinejoin="round"
              />
              <polygon
                points={points}
                fill={style.fill}
                stroke={style.stroke}
                strokeWidth={isEmphasized ? 3.5 : 2.5}
                strokeLinejoin="round"
                className={
                  enableHoverTip ? "polygon-overlay__interactive" : undefined
                }
                onMouseEnter={
                  enableHoverTip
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
                  enableHoverTip
                    ? () => {
                        setHoveredTip(null);
                      }
                    : undefined
                }
              />
              {shouldShowLabel ? (
                <g
                  transform={`translate(${center.x.toFixed(1)}, ${center.y.toFixed(1)})`}
                >
                  <rect
                    x={-pillWidth / 2}
                    y={-pillHeight / 2}
                    width={pillWidth}
                    height={pillHeight}
                    rx={5}
                    className="overlay-label-bg"
                    stroke={style.stroke}
                    strokeWidth={isSpotlight ? 1.75 : 1}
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
        },
      )}

      {preparedNoParkingZones.map(
        ({ zone, points, center, labelText, pillWidth }) => {
          const enableHoverTip = !showLabels && !hasFocusMode;

          return (
            <g
              key={zone.zone_id}
              data-testid={`noparking-overlay-${zone.zone_id}`}
              data-dimmed={hasFocusMode ? "true" : undefined}
              className={
                hasFocusMode ? "polygon-overlay__noparking--dimmed" : undefined
              }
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
                className={
                  enableHoverTip ? "polygon-overlay__interactive" : undefined
                }
                onMouseEnter={
                  enableHoverTip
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
                  enableHoverTip
                    ? () => {
                        setHoveredTip(null);
                      }
                    : undefined
                }
              />
              {showLabels && !hasFocusMode ? (
                <g
                  transform={`translate(${center.x.toFixed(1)}, ${center.y.toFixed(1)})`}
                >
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
        },
      )}
      {!showLabels && !hasFocusMode && hoveredTip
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
