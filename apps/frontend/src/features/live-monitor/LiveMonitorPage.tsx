import {
  AlertTriangle,
  Check,
  CheckCircle2,
  CircleDot,
  HelpCircle,
  LayoutGrid,
  Loader2,
  RefreshCw,
  Wifi,
} from "lucide-react";
import { useCallback, useMemo, useState } from "react";
import type { SseConnectionState } from "../../api/sse";
import type {
  SlotStatusDetail,
  ViolationResponse,
  ZoneResponse,
} from "../../api/types";
import type { AppNavigateTarget } from "../../components/AppShell";
import { StatePanel } from "../../components/StatePanel";
import { StatusBadge } from "../../components/StatusBadge";
import { formatDuration } from "../../lib/format";
import { ViolationDetailModal } from "../violations/ViolationDetailModal";
import { CameraFeedCard } from "./CameraFeedCard";
import { useLiveMonitor } from "./useLiveMonitor";
import "./live-monitor.css";

const EMPTY_SLOTS: readonly SlotStatusDetail[] = [];
const EMPTY_ZONES: readonly ZoneResponse[] = [];

export interface LiveMonitorPageProps {
  onNavigate: (target: AppNavigateTarget) => void;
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

export function LiveMonitorPage({ onNavigate }: LiveMonitorPageProps) {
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
          <section className="kpi-grid" aria-label="Thống kê trạng thái bãi đỗ">
            <article className="kpi-card kpi-card--total" data-testid="kpi-total">
              <div className="kpi-card__label">
                <StatusBadge
                  tone="info"
                  icon={<LayoutGrid size={14} aria-hidden="true" />}
                  label="Tổng ô"
                />
              </div>
              <div className="kpi-card__value kpi-card__value--total">
                {totalSlots}
              </div>
            </article>

            <article className="kpi-card kpi-card--empty" data-testid="kpi-empty">
              <div className="kpi-card__label">
                <StatusBadge
                  tone="empty"
                  icon={<Check size={14} aria-hidden="true" />}
                  label="Trống"
                />
              </div>
              <div className="kpi-card__value kpi-card__value--empty">
                {emptySlots}
              </div>
            </article>

            <article
              className="kpi-card kpi-card--occupied"
              data-testid="kpi-occupied"
            >
              <div className="kpi-card__label">
                <StatusBadge
                  tone="occupied"
                  icon={<CircleDot size={14} aria-hidden="true" />}
                  label="Đã đỗ"
                />
              </div>
              <div className="kpi-card__value kpi-card__value--occupied">
                {occupiedSlots}
              </div>
            </article>

            <article
              className="kpi-card kpi-card--unknown"
              data-testid="kpi-unknown"
            >
              <div className="kpi-card__label">
                <StatusBadge
                  tone="unknown"
                  icon={<HelpCircle size={14} aria-hidden="true" />}
                  label="Không xác định"
                />
              </div>
              <div className="kpi-card__value kpi-card__value--unknown">
                {unknownSlots}
              </div>
            </article>
          </section>

          {totalSlots === 0 && slots.length === 0 ? (
            <StatePanel
              variant="empty"
              title="Chưa có vùng ô đỗ nào"
              description="Camera đã sẵn sàng nhưng chưa được vẽ vùng PARKING_SLOT. Hãy thiết kế vùng để hệ thống bắt đầu đếm chỗ."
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

          <div
            className={`live-monitor__content${openViolations.length > 0 ? " live-monitor__content--has-alerts" : ""}`}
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
                  onEditZones={handleEditCameraZones}
                />
              ))}
            </section>

            <aside
              className="card live-alerts"
              aria-label="Cảnh báo vi phạm đang mở"
              aria-live="polite"
            >
              <div className="live-alerts__header">
                <h2 className="live-alerts__title">
                  Vi phạm đang mở ({openViolations.length})
                </h2>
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
                            <strong>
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
                              void acknowledgeViolation(violation.violation_id);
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
