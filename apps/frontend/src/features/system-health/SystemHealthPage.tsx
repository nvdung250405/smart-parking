import * as Tabs from "@radix-ui/react-tabs";
import {
  Activity,
  AlertTriangle,
  CircleOff,
  Cpu,
  Pentagon,
  RefreshCw,
  ScrollText,
  SlidersHorizontal,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getSystemHealth, isApiError, listCameras } from "../../api/client";
import type {
  CameraHealthItem,
  CameraResponse,
  ExecutionProviderOrNone,
  SystemHealthResponse,
} from "../../api/types";
import type { AppNavigateTarget } from "../../components/AppShell";
import { StatePanel } from "../../components/StatePanel";
import {
  StatusBadge,
  WorkerStatusBadge,
} from "../../components/StatusBadge";
import { isAbortError } from "../../lib/errors";
import { formatLocalTime } from "../../lib/format";
import { CameraManager } from "./CameraManager";
import { SettingsForm } from "./SettingsForm";
import { SystemLogsPanel } from "./SystemLogsPanel";
import "./system-health.css";

export interface SystemHealthPageProps {
  onNavigate: (target: AppNavigateTarget) => void;
  onDirtyChange?: ((dirty: boolean) => void) | undefined;
}

const HEALTH_POLL_INTERVAL_MS = 5000;

function ExecutionProviderBadge({
  provider,
}: {
  provider: ExecutionProviderOrNone;
}) {
  switch (provider) {
    case "CUDA":
      return (
        <StatusBadge
          tone="empty"
          icon={<Cpu size={14} aria-hidden="true" />}
          label="GPU"
        />
      );
    case "OPENVINO":
      return (
        <StatusBadge
          tone="info"
          icon={<Cpu size={14} aria-hidden="true" />}
          label="OpenVINO"
        />
      );
    case "CPU":
      return (
        <StatusBadge
          tone="violation"
          icon={<AlertTriangle size={14} aria-hidden="true" />}
          label="CPU-only"
        />
      );
    case "NONE":
      return (
        <StatusBadge
          tone="unknown"
          icon={<CircleOff size={14} aria-hidden="true" />}
          label="Chưa chạy"
        />
      );
  }
}

function getExecutionProviderDescription(
  provider: ExecutionProviderOrNone,
): string {
  switch (provider) {
    case "CUDA":
      return "Đang tăng tốc phần cứng (CUDA)";
    case "OPENVINO":
      return "Đang tăng tốc suy luận (OpenVINO)";
    case "CPU":
      return "Đang chạy chế độ CPU-only";
    case "NONE":
      return "Chưa có worker hoạt động";
  }
}

export function SystemHealthPage({
  onNavigate,
  onDirtyChange,
}: SystemHealthPageProps) {
  const [health, setHealth] = useState<SystemHealthResponse | null>(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [healthError, setHealthError] = useState<string | null>(null);

  const [cameras, setCameras] = useState<CameraResponse[]>([]);
  const [camerasLoading, setCamerasLoading] = useState(true);
  const [camerasError, setCamerasError] = useState<string | null>(null);
  const [settingsDirty, setSettingsDirty] = useState(false);
  const [cameraFormDirty, setCameraFormDirty] = useState(false);

  useEffect(() => {
    onDirtyChange?.(settingsDirty || cameraFormDirty);
  }, [settingsDirty, cameraFormDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  const healthAbortRef = useRef<AbortController | null>(null);
  const camerasAbortRef = useRef<AbortController | null>(null);

  const fetchHealth = useCallback((showSpinner: boolean) => {
    healthAbortRef.current?.abort();
    const controller = new AbortController();
    healthAbortRef.current = controller;

    if (showSpinner) {
      setHealthLoading(true);
    }

    void getSystemHealth(controller.signal)
      .then((response) => {
        if (controller.signal.aborted) {
          return;
        }
        setHealth(response);
        setHealthError(null);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || isAbortError(error)) {
          return;
        }
        setHealthError(
          isApiError(error)
            ? error.message
            : "Không thể tải trạng thái hệ thống.",
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setHealthLoading(false);
        }
      });
  }, []);

  const fetchCameras = useCallback(() => {
    camerasAbortRef.current?.abort();
    const controller = new AbortController();
    camerasAbortRef.current = controller;

    setCamerasLoading(true);
    setCamerasError(null);

    void listCameras({}, controller.signal)
      .then((response) => {
        if (controller.signal.aborted) {
          return;
        }
        setCameras(response.items);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || isAbortError(error)) {
          return;
        }
        setCamerasError(
          isApiError(error)
            ? error.message
            : "Không thể tải danh sách camera.",
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setCamerasLoading(false);
        }
      });
  }, []);

  useEffect(() => {
    fetchHealth(true);
    fetchCameras();

    const intervalId = window.setInterval(() => {
      if (document.visibilityState === "hidden") {
        return;
      }
      fetchHealth(false);
    }, HEALTH_POLL_INTERVAL_MS);

    const handleVisibilityChange = (): void => {
      if (document.visibilityState === "visible") {
        fetchHealth(false);
      }
    };
    document.addEventListener("visibilitychange", handleVisibilityChange);

    return () => {
      window.clearInterval(intervalId);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      healthAbortRef.current?.abort();
      camerasAbortRef.current?.abort();
    };
  }, [fetchCameras, fetchHealth]);

  const healthByCameraId = useMemo(() => {
    const map = new Map<string, CameraHealthItem>();
    if (health) {
      for (const item of health.cameras) {
        map.set(item.camera_id, item);
      }
    }
    return map;
  }, [health]);

  const storagePercent = useMemo(() => {
    if (!health || health.snapshot_quota_mb <= 0) {
      return 0;
    }
    return Math.min(
      100,
      Math.max(
        0,
        Math.round(
          (health.snapshot_storage_used_mb / health.snapshot_quota_mb) * 100,
        ),
      ),
    );
  }, [health]);

  const handleCamerasChanged = useCallback(() => {
    fetchCameras();
    fetchHealth(false);
  }, [fetchCameras, fetchHealth]);

  const handleEditCameraZones = useCallback(
    (cameraId: string) => {
      onNavigate(`/zones?camera=${encodeURIComponent(cameraId)}`);
    },
    [onNavigate],
  );

  return (
    <div className="health-page">
      <header className="page-header">
        <div>
          <h1 className="page-header__title">Camera &amp; Hệ thống</h1>
          <p className="page-header__subtitle">
            Theo dõi sức khỏe worker AI, dung lượng ảnh bằng chứng, quản lý
            camera và cấu hình toàn cục.
          </p>
        </div>
        <div className="health-page__header-actions">
          <span className="health-page__poll-meta">
            Tự động làm mới: 5 giây
            {health ? ` · ${health.cameras.length} camera báo cáo` : ""}
          </span>
          <button
            type="button"
            className="btn"
            onClick={() => {
              onNavigate("/zones");
            }}
          >
            <Pentagon size={15} aria-hidden="true" />
            <span>Thiết kế vùng</span>
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => {
              fetchHealth(true);
              fetchCameras();
            }}
          >
            <RefreshCw size={15} aria-hidden="true" />
            <span>Làm mới</span>
          </button>
        </div>
      </header>

      <Tabs.Root defaultValue="overview" className="health-tabs">
        <Tabs.List
          className="health-tabs__list"
          aria-label="Các mục quản trị hệ thống"
        >
          <Tabs.Trigger value="overview" className="health-tabs__trigger">
            <Activity size={15} aria-hidden="true" />
            <span>Tổng quan &amp; Camera</span>
            {cameraFormDirty ? (
              <span
                className="health-tabs__dirty-dot"
                title="Có thay đổi camera chưa lưu"
                aria-label="Có thay đổi chưa lưu"
              />
            ) : null}
          </Tabs.Trigger>

          <Tabs.Trigger value="settings" className="health-tabs__trigger">
            <SlidersHorizontal size={15} aria-hidden="true" />
            <span>Cấu hình hệ thống</span>
            {settingsDirty ? (
              <span
                className="health-tabs__dirty-dot"
                title="Có thay đổi cấu hình chưa lưu"
                aria-label="Có thay đổi chưa lưu"
              />
            ) : null}
          </Tabs.Trigger>

          <Tabs.Trigger value="logs" className="health-tabs__trigger">
            <ScrollText size={15} aria-hidden="true" />
            <span>Nhật ký sự kiện</span>
          </Tabs.Trigger>
        </Tabs.List>

        <Tabs.Content
          value="overview"
          forceMount
          className="health-tabs__panel"
        >
          {healthLoading && !health ? (
            <StatePanel
              variant="loading"
              title="Đang tải chỉ số sức khỏe hệ thống…"
              description="Vui lòng chờ trong giây lát."
            />
          ) : null}

          {healthError && !health ? (
            <StatePanel
              variant="error"
              title="Không thể tải trạng thái hệ thống"
              description={healthError}
              action={
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={() => {
                    fetchHealth(true);
                  }}
                >
                  Thử lại
                </button>
              }
            />
          ) : null}

          {health ? (
            <>
              {healthError ? (
                <div className="alert-banner alert-banner--error" role="alert">
                  Lỗi cập nhật trạng thái định kỳ: {healthError}
                </div>
              ) : null}

              <section
                className="health-kpi-grid"
                aria-label="Chỉ số sức khỏe hệ thống"
              >
                <article className="kpi-card">
                  <div className="kpi-card__label">
                    <span>Trạng thái worker AI</span>
                  </div>
                  <div className="health-kpi-card__badge-row">
                    <WorkerStatusBadge status={health.worker_status} />
                  </div>
                  <span className="health-kpi-card__sub tabular-nums">
                    Cập nhật server: {formatLocalTime(health.server_time)}
                  </span>
                </article>

                <article className="kpi-card">
                  <div className="kpi-card__label">
                    <span>Thiết bị suy luận</span>
                    <ExecutionProviderBadge
                      provider={health.execution_provider}
                    />
                  </div>
                  <div className="health-kpi-card__value-sm mono">
                    {health.execution_provider}
                  </div>
                  <span className="health-kpi-card__sub">
                    {getExecutionProviderDescription(health.execution_provider)}
                  </span>
                </article>

                <article className="kpi-card">
                  <div className="kpi-card__label">
                    <span>Tiến trình Worker (PID / RAM)</span>
                  </div>
                  <div className="health-kpi-card__value-sm mono tabular-nums">
                    {health.worker_pid !== null
                      ? `PID ${health.worker_pid}`
                      : "—"}
                  </div>
                  <span className="health-kpi-card__sub mono tabular-nums">
                    RSS:{" "}
                    {health.worker_rss_mb !== null
                      ? `${health.worker_rss_mb.toFixed(1)} MB`
                      : "—"}
                  </span>
                </article>

                <article className="kpi-card">
                  <div className="kpi-card__label">
                    <span>Dung lượng ảnh bằng chứng</span>
                    <span className="mono tabular-nums">{storagePercent}%</span>
                  </div>
                  <div className="health-kpi-card__value-sm mono tabular-nums">
                    {health.snapshot_storage_used_mb} /{" "}
                    {health.snapshot_quota_mb} MB
                  </div>
                  <div
                    className="storage-bar"
                    role="progressbar"
                    aria-label="Mức sử dụng dung lượng ảnh bằng chứng"
                    aria-valuemin={0}
                    aria-valuemax={health.snapshot_quota_mb}
                    aria-valuenow={health.snapshot_storage_used_mb}
                  >
                    <div
                      className={`storage-bar__fill${
                        storagePercent >= 90
                          ? " storage-bar__fill--danger"
                          : storagePercent >= 75
                            ? " storage-bar__fill--warn"
                            : ""
                      }`}
                      style={{ width: `${storagePercent}%` }}
                    />
                  </div>
                </article>

                <article className="kpi-card">
                  <div className="kpi-card__label">
                    <span>Phiên bản cấu hình</span>
                  </div>
                  <div className="health-kpi-card__value-sm mono tabular-nums">
                    v{health.config_version}
                  </div>
                  <span className="health-kpi-card__sub">
                    Đồng bộ tự động tới worker AI
                  </span>
                </article>
              </section>
            </>
          ) : null}

          <CameraManager
            cameras={cameras}
            healthByCameraId={healthByCameraId}
            loading={camerasLoading}
            error={camerasError}
            onReload={fetchCameras}
            onChanged={handleCamerasChanged}
            onDirtyChange={setCameraFormDirty}
            onEditZones={handleEditCameraZones}
          />
        </Tabs.Content>

        <Tabs.Content
          value="settings"
          forceMount
          className="health-tabs__panel"
        >
          <SettingsForm
            onSaved={() => {
              fetchHealth(false);
            }}
            onDirtyChange={setSettingsDirty}
          />
        </Tabs.Content>

        <Tabs.Content value="logs" className="health-tabs__panel">
          <SystemLogsPanel cameras={cameras} />
        </Tabs.Content>
      </Tabs.Root>
    </div>
  );
}
