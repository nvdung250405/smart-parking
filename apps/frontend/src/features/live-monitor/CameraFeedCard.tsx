import {
  Check,
  CircleDot,
  Eye,
  EyeOff,
  HelpCircle,
  Maximize2,
  Minimize2,
  Pause,
  Pentagon,
  Play,
  RefreshCw,
} from "lucide-react";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { getCameraStreamUrl } from "../../api/client";
import type {
  CameraResponse,
  SlotStatus,
  SlotStatusDetail,
  ZoneResponse,
} from "../../api/types";
import { ConnectivityBadge, StatusBadge } from "../../components/StatusBadge";
import { useContainedMediaRect } from "../../hooks/useContainedMediaRect";
import { useDocumentVisible } from "../../hooks/useDocumentVisible";
import { formatLocalTime } from "../../lib/format";
import { PolygonOverlay } from "./PolygonOverlay";

const EMPTY_ZONES: readonly ZoneResponse[] = [];
const STREAM_RETRY_DELAYS_MS = [2000, 4000, 8000, 15000] as const;
const MAX_AUTO_RETRIES = 5;
const LABELS_STORAGE_PREFIX = "smart-parking-camera-labels:";

function readCameraShowLabels(cameraId: string): boolean {
  try {
    const stored = window.localStorage.getItem(
      `${LABELS_STORAGE_PREFIX}${cameraId}`,
    );
    if (stored === "false") {
      return false;
    }
    if (stored === "true") {
      return true;
    }
  } catch {
    // Ignore storage read errors in restricted environments.
  }
  return true;
}

export interface CameraFeedCardProps {
  camera: CameraResponse;
  slots: readonly SlotStatusDetail[];
  noParkingZones?: readonly ZoneResponse[];
  isFocused?: boolean | undefined;
  statusFilter?: SlotStatus | null | undefined;
  highlightedSlotId?: string | null | undefined;
  spotlightSlotId?: string | null | undefined;
  externalSpotlightActive?: boolean | undefined;
  onHoverSlot?: ((zoneId: string | null) => void) | undefined;
  onSelectSlot?: ((zoneId: string, cameraId: string) => void) | undefined;
  onToggleFocus?: ((cameraId: string) => void) | undefined;
  onEditZones?: ((cameraId: string) => void) | undefined;
}

const MAX_INLINE_EMPTY_CHIPS = 4;

export const CameraFeedCard = memo(function CameraFeedCard({
  camera,
  slots,
  noParkingZones = EMPTY_ZONES,
  isFocused = false,
  statusFilter = null,
  highlightedSlotId = null,
  spotlightSlotId = null,
  externalSpotlightActive = false,
  onHoverSlot,
  onSelectSlot,
  onToggleFocus,
  onEditZones,
}: CameraFeedCardProps) {
  const [paused, setPaused] = useState(false);
  const [showLabels, setShowLabels] = useState<boolean>(() =>
    readCameraShowLabels(camera.camera_id),
  );
  const [streamError, setStreamError] = useState(false);
  const [retryAttempt, setRetryAttempt] = useState(0);
  const [autoRetryCount, setAutoRetryCount] = useState(0);

  useEffect(() => {
    setShowLabels(readCameraShowLabels(camera.camera_id));
  }, [camera.camera_id]);

  const handleToggleLabels = (): void => {
    setShowLabels((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(
          `${LABELS_STORAGE_PREFIX}${camera.camera_id}`,
          String(next),
        );
      } catch {
        // Ignore storage write errors.
      }
      return next;
    });
  };

  const {
    frameRef,
    containerSize,
    mediaRect,
    updateNaturalSizeFromImage,
  } = useContainedMediaRect();
  const imgRef = useRef<HTMLImageElement | null>(null);

  const isDocumentVisible = useDocumentVisible();
  const isOffline = !camera.enabled || camera.connectivity === "OFFLINE";
  const streamActive =
    camera.enabled &&
    camera.connectivity === "ONLINE" &&
    !paused &&
    isDocumentVisible;
  const streamActiveRef = useRef(streamActive);
  const autoRetryExhausted = autoRetryCount >= MAX_AUTO_RETRIES;
  const baseStreamUrl = useMemo(
    () => getCameraStreamUrl(camera.camera_id),
    [camera.camera_id],
  );
  const streamUrl =
    retryAttempt > 0 ? `${baseStreamUrl}?r=${retryAttempt}` : baseStreamUrl;

  useEffect(() => {
    setStreamError(false);
    setRetryAttempt(0);
    setAutoRetryCount(0);
  }, [streamActive, baseStreamUrl]);

  useEffect(() => {
    if (!streamActive || !streamError || autoRetryCount >= MAX_AUTO_RETRIES) {
      return;
    }
    const delayIndex = Math.min(
      autoRetryCount,
      STREAM_RETRY_DELAYS_MS.length - 1,
    );
    const delayMs = STREAM_RETRY_DELAYS_MS[delayIndex] ?? 2000;
    const timerId = window.setTimeout(() => {
      setAutoRetryCount((prev) => prev + 1);
      setStreamError(false);
      setRetryAttempt((prev) => prev + 1);
    }, delayMs);

    return () => {
      window.clearTimeout(timerId);
    };
  }, [streamActive, streamError, autoRetryCount]);

  useEffect(() => {
    streamActiveRef.current = streamActive;
    const imgEl = imgRef.current;
    if (!streamActive || !imgEl) {
      if (imgEl) {
        imgEl.src = "";
        imgEl.removeAttribute("src");
      }
      return;
    }

    return () => {
      streamActiveRef.current = false;
      imgEl.src = "";
      imgEl.removeAttribute("src");
    };
  }, [streamActive, baseStreamUrl]);

  const { counts, emptySlotItems } = useMemo(() => {
    let empty = 0;
    let occupied = 0;
    let unknown = 0;
    const emptyItems: SlotStatusDetail[] = [];
    for (const slot of slots) {
      const effectiveStatus = isOffline ? "UNKNOWN" : slot.status;
      if (effectiveStatus === "EMPTY") {
        empty += 1;
        emptyItems.push(slot);
      } else if (effectiveStatus === "OCCUPIED") {
        occupied += 1;
      } else {
        unknown += 1;
      }
    }
    emptyItems.sort((a, b) =>
      a.label.localeCompare(b.label, "vi", { numeric: true }),
    );
    return {
      counts: { empty, occupied, unknown },
      emptySlotItems: emptyItems,
    };
  }, [slots, isOffline]);

  const visibleEmptyChips = emptySlotItems.slice(0, MAX_INLINE_EMPTY_CHIPS);
  const remainingEmptyCount = Math.max(
    0,
    emptySlotItems.length - visibleEmptyChips.length,
  );

  return (
    <article
      className={`card camera-card${isFocused ? " camera-card--focused" : ""}`}
      data-testid={`camera-card-${camera.camera_id}`}
    >
      <div className="camera-card__header">
        <div className="camera-card__title-group">
          <h3 className="camera-card__title">{camera.name}</h3>
          {camera.enabled ? (
            <ConnectivityBadge connectivity={camera.connectivity} />
          ) : (
            <StatusBadge
              tone="unknown"
              icon={<Pause size={14} aria-hidden="true" />}
              label="Tạm tắt"
            />
          )}
        </div>
        <div className="camera-card__actions">
          {onEditZones ? (
            <button
              type="button"
              className="btn btn--sm camera-card__action-btn"
              title="Thiết kế vùng"
              aria-label="Thiết kế vùng"
              onClick={() => {
                onEditZones(camera.camera_id);
              }}
            >
              <Pentagon size={14} aria-hidden="true" />
              <span className="camera-card__action-label">Thiết kế vùng</span>
            </button>
          ) : null}
          <button
            type="button"
            className="btn btn--sm camera-card__action-btn"
            aria-pressed={!showLabels}
            aria-label={showLabels ? "Ẩn nhãn" : "Hiện nhãn"}
            title={showLabels ? "Ẩn nhãn" : "Hiện nhãn"}
            onClick={handleToggleLabels}
          >
            {showLabels ? (
              <EyeOff size={14} aria-hidden="true" />
            ) : (
              <Eye size={14} aria-hidden="true" />
            )}
            <span className="camera-card__action-label">
              {showLabels ? "Ẩn nhãn" : "Hiện nhãn"}
            </span>
          </button>
          {camera.enabled && camera.connectivity === "ONLINE" ? (
            <button
              type="button"
              className="btn btn--sm camera-card__action-btn"
              aria-label={paused ? "Tiếp tục luồng" : "Tạm dừng luồng"}
              title={paused ? "Tiếp tục luồng" : "Tạm dừng luồng"}
              onClick={() => {
                setPaused((prev) => !prev);
              }}
              aria-pressed={paused}
            >
              {paused ? (
                <Play size={14} aria-hidden="true" />
              ) : (
                <Pause size={14} aria-hidden="true" />
              )}
              <span className="camera-card__action-label">
                {paused ? "Tiếp tục" : "Tạm dừng"}
              </span>
            </button>
          ) : null}
          {onToggleFocus ? (
            <button
              type="button"
              className={`btn btn--sm camera-card__icon-btn${isFocused ? " btn--primary" : ""}`}
              aria-pressed={isFocused}
              aria-label={
                isFocused ? "Thu gọn khung camera" : "Phóng to khung camera"
              }
              title={isFocused ? "Thu gọn" : "Phóng to"}
              onClick={() => {
                onToggleFocus(camera.camera_id);
              }}
            >
              {isFocused ? (
                <Minimize2 size={14} aria-hidden="true" />
              ) : (
                <Maximize2 size={14} aria-hidden="true" />
              )}
            </button>
          ) : null}
        </div>
      </div>

      <div className="media-frame" ref={frameRef}>
        {streamActive ? (
          <img
            ref={imgRef}
            className="media-frame__img"
            src={streamUrl}
            alt={`Luồng camera trực tiếp ${camera.name}`}
            decoding="async"
            onLoad={(event) => {
              setStreamError(false);
              setAutoRetryCount(0);
              updateNaturalSizeFromImage(event.currentTarget);
            }}
            onError={() => {
              if (!streamActive || !streamActiveRef.current) {
                return;
              }
              setStreamError(true);
            }}
          />
        ) : (
          <div className="camera-card__placeholder" role="status">
            <p className="camera-card__placeholder-title">
              {!camera.enabled
                ? "Camera đang tạm tắt"
                : camera.connectivity === "OFFLINE"
                  ? "Mất kết nối camera"
                  : "Hình ảnh trực tiếp đang tạm dừng"}
            </p>
            <p className="camera-card__placeholder-desc">
              {isOffline
                ? "Tất cả ô đỗ thuộc camera này được hiển thị ở trạng thái Không xác định (?)."
                : 'Nhấn "Tiếp tục luồng" để mở lại hình ảnh trực tiếp.'}
            </p>
          </div>
        )}

        {streamActive && streamError ? (
          <div
            className="camera-card__placeholder camera-card__placeholder--error"
            role="status"
          >
            <p className="camera-card__placeholder-title">
              Không thể tải hình ảnh trực tiếp
            </p>
            <p className="camera-card__placeholder-desc">
              {autoRetryExhausted
                ? `Đã dừng tự động thử lại sau ${MAX_AUTO_RETRIES} lần. Nhấn "Thử kết nối lại" để thử lại.`
                : "Đang tự động thử kết nối lại từ bộ xử lý video."}
            </p>
            <button
              type="button"
              className="btn btn--sm"
              onClick={() => {
                setAutoRetryCount(0);
                setStreamError(false);
                setRetryAttempt((prev) => prev + 1);
              }}
            >
              <RefreshCw size={14} aria-hidden="true" />
              <span>Thử kết nối lại</span>
            </button>
          </div>
        ) : null}

        <PolygonOverlay
          slots={slots}
          noParkingZones={noParkingZones}
          cameraOffline={isOffline}
          showLabels={showLabels}
          statusFilter={statusFilter}
          highlightedSlotId={highlightedSlotId}
          externalSpotlightActive={externalSpotlightActive}
          rect={mediaRect}
          containerSize={containerSize}
        />
      </div>

      <div className="camera-card__meta">
        <div className="camera-card__counts">
          <StatusBadge
            tone="empty"
            icon={<Check size={14} aria-hidden="true" />}
            label={`${counts.empty} Trống`}
          />
          {visibleEmptyChips.length > 0 ? (
            <div
              className="camera-card__empty-chips"
              role="group"
              aria-label={`Ô trống tại ${camera.name}`}
            >
              {visibleEmptyChips.map((slot) => (
                <button
                  key={slot.zone_id}
                  type="button"
                  className="slot-chip slot-chip--compact"
                  aria-pressed={spotlightSlotId === slot.zone_id}
                  onMouseEnter={() => {
                    onHoverSlot?.(slot.zone_id);
                  }}
                  onMouseLeave={() => {
                    onHoverSlot?.(null);
                  }}
                  onFocus={() => {
                    onHoverSlot?.(slot.zone_id);
                  }}
                  onBlur={() => {
                    onHoverSlot?.(null);
                  }}
                  onClick={() => {
                    onSelectSlot?.(slot.zone_id, camera.camera_id);
                  }}
                >
                  {slot.label}
                </button>
              ))}
              {remainingEmptyCount > 0 ? (
                <span className="camera-card__empty-more tabular-nums">
                  +{remainingEmptyCount}
                </span>
              ) : null}
            </div>
          ) : null}
          <StatusBadge
            tone="occupied"
            icon={<CircleDot size={14} aria-hidden="true" />}
            label={`${counts.occupied} Đã đỗ`}
          />
          <StatusBadge
            tone="unknown"
            icon={<HelpCircle size={14} aria-hidden="true" />}
            label={`${counts.unknown} Không xác định`}
          />
        </div>
        <span className="tabular-nums">
          Khung cuối: {formatLocalTime(camera.last_frame_at)}
        </span>
      </div>
    </article>
  );
});
