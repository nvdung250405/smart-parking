import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getSystemHealth, isApiError, listCameras } from "../../api/client";
import type {
  CameraHealthItem,
  CameraResponse,
  SystemHealthResponse,
} from "../../api/types";
import type { AppRoute } from "../../components/AppShell";
import { StatePanel } from "../../components/StatePanel";
import {
  StatusBadge,
  WorkerStatusBadge,
} from "../../components/StatusBadge";
import { isAbortError } from "../../lib/errors";
import { formatLocalTime } from "../../lib/geometry";
import { CameraManager } from "./CameraManager";
import { SettingsForm } from "./SettingsForm";
import { SystemLogsPanel } from "./SystemLogsPanel";
import "./system-health.css";

export interface SystemHealthPageProps {
  onNavigate: (route: AppRoute) => void;
  onDirtyChange?: ((dirty: boolean) => void) | undefined;
}

const HEALTH_POLL_INTERVAL_MS = 5000;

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
        if (!controller.signal.aborted && showSpinner) {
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
        <div style={{ display: "flex", gap: "var(--space-2)" }}>
          <button
            type="button"
            className="btn"
            onClick={() => {
              onNavigate("/zones");
            }}
          >
            Thiết kế vùng
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => {
              fetchHealth(true);
              fetchCameras();
            }}
          >
            Làm mới
          </button>
        </div>
      </header>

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
                <WorkerStatusBadge status={health.worker_status} />
              </div>
              <div className="health-kpi-card__value-sm mono">
                {health.worker_status}
              </div>
              <span className="health-kpi-card__sub">
                Cập nhật server: {formatLocalTime(health.server_time)}
              </span>
            </article>

            <article className="kpi-card">
              <div className="kpi-card__label">
                <span>Thiết bị suy luận</span>
                {health.execution_provider === "CPU" ? (
                  <StatusBadge
                    tone="violation"
                    symbol="!"
                    label="CPU-only"
                  />
                ) : null}
              </div>
              <div className="health-kpi-card__value-sm mono">
                {health.execution_provider}
              </div>
              {health.execution_provider === "CPU" ? (
                <span className="health-kpi-card__sub">
                  Đang chạy chế độ CPU-only
                </span>
              ) : (
                <span className="health-kpi-card__sub">
                  Đang tăng tốc phần cứng
                </span>
              )}
            </article>

            <article className="kpi-card">
              <div className="kpi-card__label">
                <span>Tiến trình Worker (PID / RAM)</span>
              </div>
              <div className="health-kpi-card__value-sm mono">
                {health.worker_pid !== null ? `PID ${health.worker_pid}` : "—"}
              </div>
              <span className="health-kpi-card__sub mono">
                RSS:{" "}
                {health.worker_rss_mb !== null
                  ? `${health.worker_rss_mb.toFixed(1)} MB`
                  : "—"}
              </span>
            </article>

            <article className="kpi-card">
              <div className="kpi-card__label">
                <span>Dung lượng ảnh bằng chứng</span>
                <span className="mono">{storagePercent}%</span>
              </div>
              <div className="health-kpi-card__value-sm mono">
                {health.snapshot_storage_used_mb} / {health.snapshot_quota_mb}{" "}
                MB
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
              <div className="health-kpi-card__value-sm mono">
                v{health.config_version}
              </div>
              <span className="health-kpi-card__sub">
                Đồng bộ tự động tới worker AI
              </span>
            </article>

            <article className="kpi-card">
              <div className="kpi-card__label">
                <span>Tự động làm mới</span>
              </div>
              <div className="health-kpi-card__value-sm">5 giây</div>
              <span className="health-kpi-card__sub">
                Số camera báo cáo: {health.cameras.length}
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
      />

      <SettingsForm
        onSaved={() => {
          fetchHealth(false);
        }}
        onDirtyChange={setSettingsDirty}
      />

      <SystemLogsPanel cameras={cameras} />
    </div>
  );
}
