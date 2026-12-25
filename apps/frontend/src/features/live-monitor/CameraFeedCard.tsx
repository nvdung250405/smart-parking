import {
  Check,
  CircleDot,
  Eye,
  EyeOff,
  HelpCircle,
  Pause,
  Pentagon,
  Play,
  RefreshCw,
} from "lucide-react";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { getCameraStreamUrl } from "../../api/client";
import type {
  CameraResponse,
  SlotStatusDetail,
  ZoneResponse,
} from "../../api/types";
import { ConnectivityBadge, StatusBadge } from "../../components/StatusBadge";
import { useContainedMediaRect } from "../../hooks/useContainedMediaRect";
import { formatLocalTime } from "../../lib/format";
import { PolygonOverlay } from "./PolygonOverlay";

const EMPTY_ZONES: readonly ZoneResponse[] = [];
const STREAM_RETRY_DELAYS_MS = [2000, 4000, 8000, 15000] as const;
const MAX_AUTO_RETRIES = 5;

export interface CameraFeedCardProps {
  camera: CameraResponse;
  slots: readonly SlotStatusDetail[];
  noParkingZones?: readonly ZoneResponse[];
  onEditZones?: ((cameraId: string) => void) | undefined;
}

export const CameraFeedCard = memo(function CameraFeedCard({
  camera,
  slots,
  noParkingZones = EMPTY_ZONES,
  onEditZones,
}: CameraFeedCardProps) {
  const [paused, setPaused] = useState(false);
  const [showLabels, setShowLabels] = useState(true);
  const [streamError, setStreamError] = useState(false);
  const [retryAttempt, setRetryAttempt] = useState(0);
  const [autoRetryCount, setAutoRetryCount] = useState(0);

  const {
    frameRef,
    containerSize,
    mediaRect,
    updateNaturalSizeFromImage,
  } = useContainedMediaRect();
  const imgRef = useRef<HTMLImageElement | null>(null);

  const isOffline = !camera.enabled || camera.connectivity === "OFFLINE";
  const streamActive =
    camera.enabled && camera.connectivity === "ONLINE" && !paused;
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

  const counts = useMemo(() => {
    let empty = 0;
    let occupied = 0;
    let unknown = 0;
    for (const slot of slots) {
      const effectiveStatus = isOffline ? "UNKNOWN" : slot.status;
      if (effectiveStatus === "EMPTY") {
        empty += 1;
      } else if (effectiveStatus === "OCCUPIED") {
        occupied += 1;
      } else {
        unknown += 1;
      }
    }
    return { empty, occupied, unknown };
  }, [slots, isOffline]);

  return (
    <article
      className="card camera-card"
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
              className="btn btn--sm"
              onClick={() => {
                onEditZones(camera.camera_id);
              }}
            >
              <Pentagon size={14} aria-hidden="true" />
              <span>Thiết kế vùng</span>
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
            {showLabels ? (
              <EyeOff size={14} aria-hidden="true" />
            ) : (
              <Eye size={14} aria-hidden="true" />
            )}
            <span>{showLabels ? "Ẩn nhãn" : "Hiện nhãn"}</span>
          </button>
          {camera.enabled && camera.connectivity === "ONLINE" ? (
            <button
              type="button"
              className="btn btn--sm"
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
              <span>{paused ? "Tiếp tục luồng" : "Tạm dừng luồng"}</span>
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
                  ? "OFFLINE — Mất kết nối camera"
                  : "Luồng MJPEG đang tạm dừng"}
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
              Không thể tải khung hình MJPEG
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
        <span>Khung cuối: {formatLocalTime(camera.last_frame_at)}</span>
      </div>
    </article>
  );
});
