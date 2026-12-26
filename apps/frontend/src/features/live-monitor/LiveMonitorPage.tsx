import {
  AlertTriangle,
  Check,
  CheckCircle2,
  CircleDot,
  HelpCircle,
  LayoutGrid,
  Loader2,
  PanelRightClose,
  PanelRightOpen,
  RefreshCw,
  Wifi,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { SseConnectionState } from "../../api/sse";
import type {
  SlotStatusDetail,
  ViolationResponse,
  ZoneResponse,
} from "../../api/types";
import type { AppNavigateTarget } from "../../components/AppShell";
import { StatePanel } from "../../components/StatePanel";
import { StatusBadge } from "../../components/StatusBadge";
import { useToast } from "../../components/ToastProvider";
import { formatDuration } from "../../lib/format";
import { ViolationDetailModal } from "../violations/ViolationDetailModal";
import { CameraFeedCard } from "./CameraFeedCard";
import { useLiveMonitor } from "./useLiveMonitor";
import "./live-monitor.css";

const EMPTY_SLOTS: readonly SlotStatusDetail[] = [];
const EMPTY_ZONES: readonly ZoneResponse[] = [];

export interface LiveMonitorPageProps {
  onNavigate: (target: AppNavigateTarget) => void;
  onOpenViolationsCountChange?: ((count: number) => void) | undefined;
}

function SseStatusBadge({ state }: { state: SseConnectionState }) {
  switch (state) {
    case "connected":
      return (
        <StatusBadge
          tone="empty"
          icon={<Wifi size={14} aria-hidden="true" />}
          label="Trực tuyến"
        />
      );
    case "connecting":
      return (
        <StatusBadge
          tone="info"
          icon={<Loader2 size={14} className="icon-spin" aria-hidden="true" />}
          label="Đang kết nối"
        />
      );
    case "reconnecting":
      return (
        <StatusBadge
          tone="violation"
          icon={<AlertTriangle size={14} aria-hidden="true" />}
          label="Mất kết nối — đang thử lại"
        />
      );
  }
}

export function LiveMonitorPage({
  onNavigate,
  onOpenViolationsCountChange,
}: LiveMonitorPageProps) {
  const { showToast } = useToast();
  const {
    loading,
    error,
    actionError,
    summary,
    cameras,
    slots,
    noParkingZones,
    openViolations,
    sseState,
    acknowledgingIds,
    retry,
    acknowledgeViolation,
    applyViolationUpdate,
  } = useLiveMonitor();

  const [selectedViolation, setSelectedViolation] =
    useState<ViolationResponse | null>(null);
  const [alertsDrawerOpen, setAlertsDrawerOpen] = useState(false);
  const [focusedCameraId, setFocusedCameraId] = useState<string | null>(null);

  useEffect(() => {
    if (!loading) {
      onOpenViolationsCountChange?.(openViolations.length);
    }
  }, [loading, openViolations.length, onOpenViolationsCountChange]);

  useEffect(() => {
    if (
      focusedCameraId !== null &&
      !cameras.some((cam) => cam.camera_id === focusedCameraId)
    ) {
      setFocusedCameraId(null);
    }
  }, [cameras, focusedCameraId]);

  const handleToggleCameraFocus = useCallback((cameraId: string) => {
    setFocusedCameraId((prev) => (prev === cameraId ? null : cameraId));
  }, []);

  const slotsByCamera = useMemo(() => {
    const map = new Map<string, SlotStatusDetail[]>();
    for (const slot of slots) {
      const existing = map.get(slot.camera_id);
      if (existing) {
        existing.push(slot);
      } else {
        map.set(slot.camera_id, [slot]);
      }
    }
    return map;
  }, [slots]);

  const noParkingZonesByCamera = useMemo(() => {
    const map = new Map<string, ZoneResponse[]>();
    for (const zone of noParkingZones) {
      const existing = map.get(zone.camera_id);
      if (existing) {
        existing.push(zone);
      } else {
        map.set(zone.camera_id, [zone]);
      }
    }
    return map;
  }, [noParkingZones]);

  const handleCloseViolationModal = useCallback(() => {
    setSelectedViolation(null);
  }, []);

  const handleViolationUpdated = useCallback(
    (updated: ViolationResponse) => {
      applyViolationUpdate(updated);
      setSelectedViolation((prev) =>
        prev && prev.violation_id === updated.violation_id ? updated : prev,
      );
    },
    [applyViolationUpdate],
  );

  const handleEditCameraZones = useCallback(
    (cameraId: string) => {
      onNavigate(`/zones?camera=${encodeURIComponent(cameraId)}`);
    },
    [onNavigate],
  );

  const activeSelectedViolation = selectedViolation
    ? (openViolations.find(
        (v) => v.violation_id === selectedViolation.violation_id,
      ) ?? selectedViolation)
    : null;

  const totalSlots = summary?.total_slots ?? 0;
  const emptySlots = summary?.empty_slots ?? 0;
  const occupiedSlots = summary?.occupied_slots ?? 0;
  const unknownSlots = summary?.unknown_slots ?? 0;
  const occupiedPct =
    totalSlots > 0 ? Math.round((occupiedSlots / totalSlots) * 100) : 0;
  const emptyPct = totalSlots > 0 ? (emptySlots / totalSlots) * 100 : 0;
  const occupiedBarPct =
    totalSlots > 0 ? (occupiedSlots / totalSlots) * 100 : 0;
  const unknownPct = totalSlots > 0 ? (unknownSlots / totalSlots) * 100 : 0;
  const hasAlerts = openViolations.length > 0;
  const isAlertsExpanded =
    hasAlerts || Boolean(actionError) || alertsDrawerOpen;

  return (
    <div className="live-monitor">
      <header className="page-header">
        <div>
          <h1 className="page-header__title">Giám sát trực tiếp</h1>
          <p className="page-header__subtitle">
            Theo dõi trạng thái ô đỗ theo thời gian thực và cảnh báo đỗ sai quy
            định.
          </p>
        </div>
        <div className="live-monitor__header-actions">
          <SseStatusBadge state={sseState} />
          <button
            type="button"
            className="btn"
            onClick={retry}
            disabled={loading}
          >
            <RefreshCw size={15} aria-hidden="true" />
            <span>Làm mới</span>
          </button>
        </div>
      </header>

      {loading ? (
        <div aria-busy="true" aria-label="Đang tải dữ liệu giám sát">
          <div className="kpi-grid">
            <div className="skeleton-block live-monitor__skeleton-kpi" />
            <div className="skeleton-block live-monitor__skeleton-kpi" />
            <div className="skeleton-block live-monitor__skeleton-kpi" />
            <div className="skeleton-block live-monitor__skeleton-kpi" />
          </div>
          <div className="live-monitor__content live-monitor__skeleton-body">
            <div className="skeleton-block live-monitor__skeleton-feed" />
            <div className="skeleton-block live-monitor__skeleton-alerts" />
          </div>
        </div>
      ) : error ? (
        <StatePanel
          variant="error"
          title="Không thể tải màn hình giám sát"
          description={error}
          action={
            <button type="button" className="btn btn--primary" onClick={retry}>
              Thử lại
            </button>
          }
        />
      ) : cameras.length === 0 ? (
        <StatePanel
          variant="empty"
          title="Chưa có camera nào được cấu hình"
          description="Hãy thêm camera RTSP hoặc video mẫu để bắt đầu giám sát bãi đỗ."
          action={
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => {
                onNavigate("/health");
              }}
            >
              Đi tới Camera &amp; Hệ thống
            </button>
          }
        />
      ) : (
        <>
          <section className="kpi-band" aria-label="Thống kê trạng thái bãi đỗ">
            <div className="kpi-grid">
              <article className="kpi-card kpi-card--total" data-testid="kpi-total">
                <div className="kpi-card__title kpi-card__title--total">
                  <LayoutGrid size={15} aria-hidden="true" />
                  <span>Tổng ô</span>
                </div>
                <div className="kpi-card__value kpi-card__value--total tabular-nums">
                  {totalSlots}
                </div>
              </article>

              <article className="kpi-card kpi-card--empty" data-testid="kpi-empty">
                <div className="kpi-card__title kpi-card__title--empty">
                  <Check size={15} aria-hidden="true" />
                  <span>Trống</span>
                </div>
                <div className="kpi-card__value kpi-card__value--empty tabular-nums">
                  {emptySlots}
                </div>
              </article>

              <article
                className="kpi-card kpi-card--occupied"
                data-testid="kpi-occupied"
              >
                <div className="kpi-card__title kpi-card__title--occupied">
                  <CircleDot size={15} aria-hidden="true" />
                  <span>Đã đỗ</span>
                </div>
                <div className="kpi-card__value kpi-card__value--occupied tabular-nums">
                  {occupiedSlots}
                </div>
              </article>

              <article
                className="kpi-card kpi-card--unknown"
                data-testid="kpi-unknown"
              >
                <div className="kpi-card__title kpi-card__title--unknown">
                  <HelpCircle size={15} aria-hidden="true" />
                  <span>Không xác định</span>
                </div>
                <div className="kpi-card__value kpi-card__value--unknown tabular-nums">
                  {unknownSlots}
                </div>
              </article>
            </div>

            {totalSlots > 0 ? (
              <div className="occupancy-summary">
                <div className="occupancy-summary__meta">
                  <span className="occupancy-summary__label">
                    Tỷ lệ lấp đầy
                  </span>
                  <span className="occupancy-summary__value tabular-nums">
                    Đã đỗ {occupiedSlots}/{totalSlots} ({occupiedPct}%)
                  </span>
                </div>
                <div
                  className="occupancy-bar"
                  role="img"
                  aria-label={`Phân bổ ô đỗ: ${occupiedSlots} đã đỗ (${occupiedPct}%), ${emptySlots} trống, ${unknownSlots} không xác định trên tổng ${totalSlots} ô.`}
                >
                  <span
                    className="occupancy-bar__segment occupancy-bar__segment--occupied"
                    style={{ width: `${occupiedBarPct}%` }}
                  />
                  <span
                    className="occupancy-bar__segment occupancy-bar__segment--empty"
                    style={{ width: `${emptyPct}%` }}
                  />
                  <span
                    className="occupancy-bar__segment occupancy-bar__segment--unknown"
                    style={{ width: `${unknownPct}%` }}
                  />
                </div>
              </div>
            ) : null}
          </section>

          {totalSlots === 0 && slots.length === 0 ? (
            <StatePanel
              variant="empty"
              title="Chưa có vùng ô đỗ nào"
              description="Camera đã sẵn sàng nhưng chưa được vẽ vùng ô đỗ xe. Hãy thiết kế vùng để hệ thống bắt đầu đếm chỗ."
              action={
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={() => {
                    onNavigate("/zones");
                  }}
                >
                  Đi tới Thiết kế vùng
                </button>
              }
            />
          ) : null}

          {!isAlertsExpanded ? (
            <div
              className="live-alerts-bar"
              role="region"
              aria-label="Thanh cảnh báo vi phạm thu gọn"
            >
              <span className="live-alerts-bar__status tabular-nums">
                <CheckCircle2 size={16} aria-hidden="true" />
                <span>Vi phạm đang mở (0)</span>
              </span>
              <div className="live-alerts-bar__actions">
                <button
                  type="button"
                  className="btn btn--sm"
                  aria-expanded="false"
                  onClick={() => {
                    setAlertsDrawerOpen(true);
                  }}
                >
                  <PanelRightOpen size={14} aria-hidden="true" />
                  <span>Mở bảng</span>
                </button>
                <button
                  type="button"
                  className="btn btn--sm"
                  onClick={() => {
                    onNavigate("/violations");
                  }}
                >
                  Xem tất cả
                </button>
              </div>
            </div>
          ) : null}

          <div
            className={`live-monitor__content${hasAlerts ? " live-monitor__content--has-alerts" : ""}${!isAlertsExpanded ? " live-monitor__content--alerts-collapsed" : ""}`}
          >
            <section
              className="live-monitor__cameras"
              aria-label="Danh sách camera giám sát"
            >
              {cameras.map((camera) => (
                <CameraFeedCard
                  key={camera.camera_id}
                  camera={camera}
                  slots={slotsByCamera.get(camera.camera_id) ?? EMPTY_SLOTS}
                  noParkingZones={
                    noParkingZonesByCamera.get(camera.camera_id) ?? EMPTY_ZONES
                  }
                  isFocused={focusedCameraId === camera.camera_id}
                  onToggleFocus={handleToggleCameraFocus}
                  onEditZones={handleEditCameraZones}
                />
              ))}
            </section>

            {isAlertsExpanded ? (
              <aside
                className={`card live-alerts${hasAlerts ? " live-alerts--urgent" : ""}`}
                aria-label="Cảnh báo vi phạm đang mở"
                aria-live="polite"
              >
                <div className="live-alerts__header">
                  <h2 className="live-alerts__title tabular-nums">
                    Vi phạm đang mở ({openViolations.length})
                  </h2>
                  <div className="live-alerts__header-actions">
                    {!hasAlerts && !actionError ? (
                      <button
                        type="button"
                        className="btn btn--sm"
                        aria-expanded="true"
                        onClick={() => {
                          setAlertsDrawerOpen(false);
                        }}
                      >
                        <PanelRightClose size={14} aria-hidden="true" />
                        <span>Thu gọn</span>
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className="btn btn--sm"
                      onClick={() => {
                        onNavigate("/violations");
                      }}
                    >
                      Xem tất cả
                    </button>
                  </div>
                </div>

              {actionError ? (
                <div className="alert-banner alert-banner--error" role="alert">
                  <AlertTriangle size={16} aria-hidden="true" />
                  <span>{actionError}</span>
                </div>
              ) : null}

              {openViolations.length === 0 ? (
                <p className="live-alerts__empty">
                  <CheckCircle2 size={16} aria-hidden="true" />
                  <span>Hiện không có cảnh báo vi phạm nào chưa xác nhận.</span>
                </p>
              ) : (
                <ul className="live-alerts__list">
                  {openViolations.map((violation) => {
                    const isBusy = acknowledgingIds.has(violation.violation_id);
                    return (
                      <li
                        key={violation.violation_id}
                        className="live-alert-item"
                        data-testid={`open-violation-${violation.violation_id}`}
                      >
                        <div className="live-alert-item__top">
                          <div>
                            <p className="live-alert-item__zone">
                              <AlertTriangle size={14} aria-hidden="true" />
                              <span>{violation.zone_label_snapshot}</span>
                            </p>
                            <p className="live-alert-item__camera">
                              {violation.camera_name_snapshot}
                            </p>
                          </div>
                          <StatusBadge
                            tone="violation"
                            icon={<AlertTriangle size={14} aria-hidden="true" />}
                            label={
                              violation.termination_reason === "CAMERA_OFFLINE"
                                ? "Mất tín hiệu"
                                : violation.ended_at
                                  ? "Đã rời vùng"
                                  : "Đang vi phạm"
                            }
                          />
                        </div>
                        <div className="live-alert-item__meta">
                          <span>
                            Thời lượng:{" "}
                            <strong className="tabular-nums">
                              {formatDuration(violation.duration_sec)}
                            </strong>
                          </span>
                          {violation.termination_reason ? (
                            <span className="field-hint">
                              {violation.termination_reason === "VEHICLE_LEFT"
                                ? "Xe đã rời đi"
                                : "Camera mất kết nối"}
                            </span>
                          ) : null}
                        </div>
                        <div className="live-alert-item__actions">
                          <button
                            type="button"
                            className="btn btn--sm"
                            disabled={isBusy}
                            onClick={() => {
                              setSelectedViolation(violation);
                            }}
                          >
                            Xem chi tiết
                          </button>
                          <button
                            type="button"
                            className="btn btn--sm btn--primary"
                            disabled={isBusy}
                            onClick={() => {
                              void acknowledgeViolation(
                                violation.violation_id,
                              ).then((ok) => {
                                if (ok) {
                                  showToast({
                                    tone: "success",
                                    message: "Đã xác nhận cảnh báo vi phạm.",
                                  });
                                }
                              });
                            }}
                          >
                            {isBusy ? "Đang xác nhận…" : "Xác nhận"}
                          </button>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
              </aside>
            ) : null}
          </div>
        </>
      )}
      {activeSelectedViolation ? (
        <ViolationDetailModal
          violation={activeSelectedViolation}
          onClose={handleCloseViolationModal}
          onUpdated={handleViolationUpdated}
        />
      ) : null}
    </div>
  );
}
