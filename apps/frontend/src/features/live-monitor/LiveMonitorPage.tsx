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
  X,
} from "lucide-react";
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { SseConnectionState } from "../../api/sse";
import type {
  CameraResponse,
  SlotStatus,
  SlotStatusDetail,
  ViolationResponse,
  ZoneResponse,
} from "../../api/types";
import type { AppNavigateTarget } from "../../components/AppShell";
import { StatePanel } from "../../components/StatePanel";
import { StatusBadge } from "../../components/StatusBadge";
import { useToast } from "../../components/ToastProvider";
import { formatDuration } from "../../lib/format";
import { CameraFeedCard } from "./CameraFeedCard";
import { useLiveMonitor } from "./useLiveMonitor";
import "./live-monitor.css";

const ViolationDetailModal = lazy(() =>
  import("../violations/ViolationDetailModal").then((m) => ({
    default: m.ViolationDetailModal,
  })),
);

const EMPTY_SLOTS: readonly SlotStatusDetail[] = [];
const EMPTY_ZONES: readonly ZoneResponse[] = [];

function areSlotArraysShallowEqual(
  prev: readonly SlotStatusDetail[],
  next: readonly SlotStatusDetail[],
): boolean {
  if (prev.length !== next.length) {
    return false;
  }
  for (let i = 0; i < prev.length; i += 1) {
    if (prev[i] !== next[i]) {
      return false;
    }
  }
  return true;
}

export interface LiveMonitorPageProps {
  onNavigate: (target: AppNavigateTarget) => void;
  onOpenViolationsCountChange?: ((count: number) => void) | undefined;
}

interface EmptySlotChipItem {
  zone_id: string;
  camera_id: string;
  camera_name: string;
  label: string;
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
  const [statusFilter, setStatusFilter] = useState<SlotStatus | null>(null);
  const [spotlightSlotId, setSpotlightSlotId] = useState<string | null>(null);
  const [hoveredSlotId, setHoveredSlotId] = useState<string | null>(null);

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

  useEffect(() => {
    if (
      spotlightSlotId !== null &&
      !slots.some((slot) => slot.zone_id === spotlightSlotId)
    ) {
      setSpotlightSlotId(null);
    }
    if (
      hoveredSlotId !== null &&
      !slots.some((slot) => slot.zone_id === hoveredSlotId)
    ) {
      setHoveredSlotId(null);
    }
  }, [slots, spotlightSlotId, hoveredSlotId]);

  useEffect(() => {
    if (
      selectedViolation !== null ||
      (spotlightSlotId === null && statusFilter === null)
    ) {
      return;
    }

    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key !== "Escape") {
        return;
      }
      if (document.querySelector('[role="dialog"], [role="alertdialog"]')) {
        return;
      }
      event.preventDefault();
      setSpotlightSlotId(null);
      setHoveredSlotId(null);
      setStatusFilter(null);
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [selectedViolation, spotlightSlotId, statusFilter]);

  const handleToggleCameraFocus = useCallback((cameraId: string) => {
    setFocusedCameraId((prev) => (prev === cameraId ? null : cameraId));
  }, []);

  const handleClearFocusFilter = useCallback(() => {
    setStatusFilter(null);
    setSpotlightSlotId(null);
    setHoveredSlotId(null);
  }, []);

  const handleToggleStatusFilter = useCallback((nextStatus: SlotStatus) => {
    setSpotlightSlotId(null);
    setHoveredSlotId(null);
    setStatusFilter((prev) => (prev === nextStatus ? null : nextStatus));
  }, []);

  const handleToggleSpotlightSlot = useCallback(
    (zoneId: string, cameraId: string) => {
      setSpotlightSlotId((prev) => {
        const next = prev === zoneId ? null : zoneId;
        if (next !== null) {
          const cards = document.querySelectorAll<HTMLElement>(
            "[data-testid]",
          );
          const expectedTestId = `camera-card-${cameraId}`;
          for (const card of cards) {
            if (card.dataset.testid === expectedTestId) {
              if (typeof card.scrollIntoView === "function") {
                card.scrollIntoView({ behavior: "smooth", block: "nearest" });
              }
              break;
            }
          }
        }
        return next;
      });
    },
    [],
  );

  const handleHoverSlot = useCallback((zoneId: string | null) => {
    setHoveredSlotId(zoneId);
  }, []);

  const cameraById = useMemo(() => {
    const map = new Map<string, CameraResponse>();
    for (const camera of cameras) {
      map.set(camera.camera_id, camera);
    }
    return map;
  }, [cameras]);

  const emptySlotsList = useMemo((): EmptySlotChipItem[] => {
    const list: EmptySlotChipItem[] = [];
    for (const slot of slots) {
      const camera = cameraById.get(slot.camera_id);
      if (
        !camera ||
        !camera.enabled ||
        camera.connectivity !== "ONLINE" ||
        slot.status !== "EMPTY"
      ) {
        continue;
      }
      list.push({
        zone_id: slot.zone_id,
        camera_id: slot.camera_id,
        camera_name: camera.name,
        label: slot.label,
      });
    }
    list.sort((a, b) => {
      const camCmp = a.camera_name.localeCompare(b.camera_name, "vi", {
        numeric: true,
      });
      if (camCmp !== 0) {
        return camCmp;
      }
      return a.label.localeCompare(b.label, "vi", { numeric: true });
    });
    return list;
  }, [slots, cameraById]);

  const prevSlotsByCameraRef = useRef<Map<string, SlotStatusDetail[]>>(
    new Map(),
  );

  const slotsByCamera = useMemo(() => {
    const grouped = new Map<string, SlotStatusDetail[]>();
    for (const slot of slots) {
      const existing = grouped.get(slot.camera_id);
      if (existing) {
        existing.push(slot);
      } else {
        grouped.set(slot.camera_id, [slot]);
      }
    }
    const prevMap = prevSlotsByCameraRef.current;
    const stable = new Map<string, SlotStatusDetail[]>();
    for (const [cameraId, nextList] of grouped.entries()) {
      const prevList = prevMap.get(cameraId);
      if (prevList && areSlotArraysShallowEqual(prevList, nextList)) {
        stable.set(cameraId, prevList);
      } else {
        stable.set(cameraId, nextList);
      }
    }
    prevSlotsByCameraRef.current = stable;
    return stable;
  }, [slots]);

  const slotCameraById = useMemo(() => {
    const map = new Map<string, string>();
    for (const slot of slots) {
      map.set(slot.zone_id, slot.camera_id);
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
  const hasAlerts = openViolations.length > 0;
  const isAlertsExpanded =
    hasAlerts || Boolean(actionError) || alertsDrawerOpen;
  const highlightedSlotId = hoveredSlotId ?? spotlightSlotId;
  const highlightedCameraId = highlightedSlotId
    ? (slotCameraById.get(highlightedSlotId) ?? null)
    : null;
  const spotlightCameraId = spotlightSlotId
    ? (slotCameraById.get(spotlightSlotId) ?? null)
    : null;
  const hasActiveFilter = statusFilter !== null || spotlightSlotId !== null;
  const showCameraPrefix = cameras.length > 1;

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
              <button
                type="button"
                className="kpi-card kpi-card--interactive kpi-card--total"
                data-testid="kpi-total"
                aria-pressed={!hasActiveFilter}
                title="Xem tất cả các ô đỗ"
                onClick={handleClearFocusFilter}
              >
                <span className="kpi-card__title kpi-card__title--total">
                  <LayoutGrid size={15} aria-hidden="true" />
                  <span>Tổng ô</span>
                </span>
                <span className="kpi-card__value kpi-card__value--total tabular-nums">
                  {totalSlots}
                </span>
              </button>

              <button
                type="button"
                className="kpi-card kpi-card--interactive kpi-card--empty"
                data-testid="kpi-empty"
                aria-pressed={statusFilter === "EMPTY"}
                title="Chỉ làm nổi bật các ô đang trống"
                onClick={() => {
                  handleToggleStatusFilter("EMPTY");
                }}
              >
                <span className="kpi-card__title kpi-card__title--empty">
                  <Check size={15} aria-hidden="true" />
                  <span>Trống</span>
                </span>
                <span className="kpi-card__value kpi-card__value--empty tabular-nums">
                  {emptySlots}
                </span>
              </button>

              <button
                type="button"
                className="kpi-card kpi-card--interactive kpi-card--occupied"
                data-testid="kpi-occupied"
                aria-pressed={statusFilter === "OCCUPIED"}
                title="Chỉ làm nổi bật các ô đã đỗ"
                onClick={() => {
                  handleToggleStatusFilter("OCCUPIED");
                }}
              >
                <span className="kpi-card__title kpi-card__title--occupied">
                  <CircleDot size={15} aria-hidden="true" />
                  <span>Đã đỗ</span>
                </span>
                <span className="kpi-card__value-group">
                  <span className="kpi-card__value kpi-card__value--occupied tabular-nums">
                    {occupiedSlots}
                  </span>
                  {totalSlots > 0 ? (
                    <span className="kpi-card__pct tabular-nums">
                      {occupiedPct}%
                    </span>
                  ) : null}
                </span>
              </button>

              <button
                type="button"
                className="kpi-card kpi-card--interactive kpi-card--unknown"
                data-testid="kpi-unknown"
                aria-pressed={statusFilter === "UNKNOWN"}
                title="Chỉ làm nổi bật các ô không xác định"
                onClick={() => {
                  handleToggleStatusFilter("UNKNOWN");
                }}
              >
                <span className="kpi-card__title kpi-card__title--unknown">
                  <HelpCircle size={15} aria-hidden="true" />
                  <span>Không xác định</span>
                </span>
                <span className="kpi-card__value kpi-card__value--unknown tabular-nums">
                  {unknownSlots}
                </span>
              </button>
            </div>

            {totalSlots > 0 ? (
              <div
                className="available-slots-strip"
                data-testid="available-slots-strip"
                role="region"
                aria-label="Định vị ô đang trống"
              >
                {emptySlotsList.length > 0 ? (
                  <>
                    <span className="available-slots-strip__title">
                      <Check size={15} aria-hidden="true" />
                      <span>
                        Ô đang trống (
                        <span className="tabular-nums">
                          {emptySlotsList.length}
                        </span>
                        ):
                      </span>
                    </span>
                    <div
                      className="available-slots-strip__chips"
                      role="group"
                      aria-label="Danh sách ô đang trống"
                    >
                      {emptySlotsList.map((item) => (
                        <button
                          key={item.zone_id}
                          type="button"
                          className="slot-chip"
                          data-testid={`empty-slot-chip-${item.zone_id}`}
                          aria-pressed={spotlightSlotId === item.zone_id}
                          onMouseEnter={() => {
                            setHoveredSlotId(item.zone_id);
                          }}
                          onMouseLeave={() => {
                            setHoveredSlotId((prev) =>
                              prev === item.zone_id ? null : prev,
                            );
                          }}
                          onFocus={() => {
                            setHoveredSlotId(item.zone_id);
                          }}
                          onBlur={() => {
                            setHoveredSlotId((prev) =>
                              prev === item.zone_id ? null : prev,
                            );
                          }}
                          onClick={() => {
                            handleToggleSpotlightSlot(
                              item.zone_id,
                              item.camera_id,
                            );
                          }}
                        >
                          {showCameraPrefix
                            ? `${item.camera_name} · ${item.label}`
                            : item.label}
                        </button>
                      ))}
                    </div>
                    <div className="available-slots-strip__actions">
                      {hasActiveFilter ? (
                        <button
                          type="button"
                          className="btn btn--sm"
                          onClick={handleClearFocusFilter}
                        >
                          <X size={13} aria-hidden="true" />
                          <span>Bỏ lọc</span>
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className={`btn btn--sm${statusFilter === "EMPTY" ? " btn--primary" : ""}`}
                        aria-pressed={statusFilter === "EMPTY"}
                        onClick={() => {
                          handleToggleStatusFilter("EMPTY");
                        }}
                      >
                        Chỉ hiện ô trống
                      </button>
                    </div>
                  </>
                ) : (
                  <>
                    <span className="available-slots-strip__empty-msg">
                      <CircleDot size={15} aria-hidden="true" />
                      <span>
                        Hiện không còn ô trống (
                        <span className="tabular-nums">
                          {occupiedSlots}/{totalSlots}
                        </span>{" "}
                        đã đỗ
                        {unknownSlots > 0 ? (
                          <>
                            {" · "}
                            <span className="tabular-nums">
                              {unknownSlots}
                            </span>{" "}
                            không xác định
                          </>
                        ) : null}
                        )
                      </span>
                    </span>
                    {hasActiveFilter ? (
                      <div className="available-slots-strip__actions">
                        <button
                          type="button"
                          className="btn btn--sm"
                          onClick={handleClearFocusFilter}
                        >
                          <X size={13} aria-hidden="true" />
                          <span>Bỏ lọc</span>
                        </button>
                      </div>
                    ) : null}
                  </>
                )}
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
                  statusFilter={statusFilter}
                  highlightedSlotId={
                    highlightedCameraId === camera.camera_id
                      ? highlightedSlotId
                      : null
                  }
                  spotlightSlotId={
                    spotlightCameraId === camera.camera_id
                      ? spotlightSlotId
                      : null
                  }
                  externalSpotlightActive={
                    highlightedSlotId !== null &&
                    highlightedCameraId !== camera.camera_id
                  }
                  onHoverSlot={handleHoverSlot}
                  onSelectSlot={handleToggleSpotlightSlot}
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
                    <span>
                      Hiện không có cảnh báo vi phạm nào chưa xác nhận.
                    </span>
                  </p>
                ) : (
                  <ul className="live-alerts__list">
                    {openViolations.map((violation) => {
                      const isBusy = acknowledgingIds.has(
                        violation.violation_id,
                      );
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
                              icon={
                                <AlertTriangle size={14} aria-hidden="true" />
                              }
                              label={
                                violation.termination_reason ===
                                "CAMERA_OFFLINE"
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
        <Suspense fallback={null}>
          <ViolationDetailModal
            violation={activeSelectedViolation}
            onClose={handleCloseViolationModal}
            onUpdated={handleViolationUpdated}
          />
        </Suspense>
      ) : null}
    </div>
  );
}
