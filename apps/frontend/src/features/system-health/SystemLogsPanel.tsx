import { ArrowRight, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { listSystemLogs } from "../../api/client";
import type {
  CameraLogEventType,
  CameraResponse,
  CameraStatusLogItem,
} from "../../api/types";
import { StatePanel } from "../../components/StatePanel";
import { ConnectivityBadge } from "../../components/StatusBadge";
import { useCursorPagination } from "../../hooks/useCursorPagination";
import { formatLocalTime } from "../../lib/format";

export interface SystemLogsPanelProps {
  cameras: CameraResponse[];
}

const LOG_PAGE_LIMIT = 20;

const EVENT_TYPE_OPTIONS: readonly CameraLogEventType[] = [
  "CONNECTIVITY_CHANGE",
  "STREAM_ERROR",
  "WORKER_RESTART",
  "EOF_LOOP_RESET",
];

const EVENT_TYPE_LABELS: Record<CameraLogEventType, string> = {
  CONNECTIVITY_CHANGE: "Đổi kết nối",
  STREAM_ERROR: "Lỗi luồng",
  WORKER_RESTART: "Khởi động lại AI",
  EOF_LOOP_RESET: "Lặp lại video",
};

export function SystemLogsPanel({ cameras }: SystemLogsPanelProps) {
  const [cameraId, setCameraId] = useState("");
  const [eventType, setEventType] = useState<"" | CameraLogEventType>("");

  const cameraNameById = useMemo(() => {
    const map = new Map<string, string>();
    for (const cam of cameras) {
      map.set(cam.camera_id, cam.name);
    }
    return map;
  }, [cameras]);

  useEffect(() => {
    if (cameraId && !cameras.some((cam) => cam.camera_id === cameraId)) {
      setCameraId("");
    }
  }, [cameraId, cameras]);

  const fetchLogsPage = useCallback(
    (cursor: string | undefined, signal: AbortSignal) => {
      const query: {
        cameraId?: string;
        eventType?: CameraLogEventType;
        limit: number;
        cursor?: string;
      } = { limit: LOG_PAGE_LIMIT };
      if (cameraId) {
        query.cameraId = cameraId;
      }
      if (eventType) {
        query.eventType = eventType;
      }
      if (cursor) {
        query.cursor = cursor;
      }
      return listSystemLogs(query, signal);
    },
    [cameraId, eventType],
  );

  const getLogKey = useCallback((entry: CameraStatusLogItem) => entry.log_id, []);

  const {
    items,
    nextCursor,
    hasMore,
    loading,
    loadingMore,
    errorMessage,
    loadMoreError,
    loadMore,
    reload,
  } = useCursorPagination({
    fetchPage: fetchLogsPage,
    getItemKey: getLogKey,
    fallbackErrorMessage: "Không thể tải nhật ký hệ thống.",
    fallbackLoadMoreErrorMessage: "Không thể tải thêm nhật ký hệ thống.",
  });

  return (
    <section className="card" aria-label="Nhật ký hệ thống và camera">
      <div className="section-header">
        <div>
          <h2 className="section-header__title">Nhật ký sự kiện</h2>
          <p className="section-header__subtitle">
            Theo dõi thay đổi kết nối camera, lỗi luồng video và các lần bộ xử
            lý AI khởi động lại.
          </p>
        </div>
        <button
          type="button"
          className="btn"
          disabled={loading}
          onClick={reload}
        >
          <RefreshCw size={15} aria-hidden="true" />
          <span>Làm mới nhật ký</span>
        </button>
      </div>

      <div className="logs-filters">
        <div className="field-group">
          <label className="field-label" htmlFor="log-filter-camera">
            Camera
          </label>
          <select
            id="log-filter-camera"
            className="field-select"
            value={cameraId}
            onChange={(event) => {
              setCameraId(event.target.value);
            }}
          >
            <option value="">Tất cả</option>
            {cameras.map((cam) => (
              <option key={cam.camera_id} value={cam.camera_id}>
                {cam.name}
              </option>
            ))}
          </select>
        </div>

        <div className="field-group">
          <label className="field-label" htmlFor="log-filter-event">
            Loại sự kiện
          </label>
          <select
            id="log-filter-event"
            className="field-select"
            value={eventType}
            onChange={(event) => {
              setEventType(event.target.value as "" | CameraLogEventType);
            }}
          >
            <option value="">Tất cả</option>
            {EVENT_TYPE_OPTIONS.map((option) => (
              <option key={option} value={option} title={option}>
                {EVENT_TYPE_LABELS[option]}
              </option>
            ))}
          </select>
        </div>

        <button
          type="button"
          className="btn"
          onClick={() => {
            setCameraId("");
            setEventType("");
          }}
        >
          Xóa bộ lọc
        </button>
      </div>

      {loading ? (
        <StatePanel
          variant="loading"
          title="Đang tải nhật ký sự kiện…"
          description="Vui lòng chờ trong giây lát."
        />
      ) : null}

      {!loading && errorMessage ? (
        <StatePanel
          variant="error"
          title="Không thể tải nhật ký sự kiện"
          description={errorMessage}
          action={
            <button
              type="button"
              className="btn btn--primary"
              onClick={reload}
            >
              Thử lại
            </button>
          }
        />
      ) : null}

      {!loading && !errorMessage && items.length === 0 ? (
        <StatePanel
          variant="empty"
          title="Chưa có bản ghi nhật ký phù hợp"
          description="Không tìm thấy sự kiện nào khớp với bộ lọc hiện tại."
          action={
            cameraId || eventType ? (
              <button
                type="button"
                className="btn"
                onClick={() => {
                  setCameraId("");
                  setEventType("");
                }}
              >
                Xóa bộ lọc
              </button>
            ) : undefined
          }
        />
      ) : null}

      {!loading && !errorMessage && items.length > 0 ? (
        <>
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Thời điểm</th>
                  <th scope="col">Camera</th>
                  <th scope="col">Loại sự kiện</th>
                  <th scope="col">Chuyển trạng thái</th>
                  <th scope="col">Thông điệp</th>
                </tr>
              </thead>
              <tbody>
                {items.map((entry) => {
                  const camLabel = entry.camera_id
                    ? (cameraNameById.get(entry.camera_id) ?? entry.camera_id)
                    : "Hệ thống";
                  return (
                    <tr key={entry.log_id}>
                      <td className="tabular-nums logs-time-cell">
                        {formatLocalTime(entry.occurred_at)}
                      </td>
                      <td>{camLabel}</td>
                      <td title={entry.event_type}>
                        {EVENT_TYPE_LABELS[entry.event_type]}
                      </td>
                      <td>
                        {entry.new_connectivity ? (
                          <span className="logs-transition">
                            {entry.previous_connectivity ? (
                              <>
                                <ConnectivityBadge
                                  connectivity={entry.previous_connectivity}
                                />
                                <ArrowRight size={14} aria-hidden="true" />
                              </>
                            ) : null}
                            <ConnectivityBadge
                              connectivity={entry.new_connectivity}
                            />
                          </span>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td>{entry.message}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {loadMoreError ? (
            <div
              className="alert-banner alert-banner--error alert-banner--spaced-top"
              role="alert"
            >
              {loadMoreError}
            </div>
          ) : null}

          <div className="logs-pagination">
            <span className="field-hint tabular-nums">
              Đang hiển thị {items.length} sự kiện
            </span>
            {hasMore && nextCursor ? (
              <button
                type="button"
                className="btn"
                disabled={loadingMore}
                onClick={loadMore}
              >
                {loadingMore ? "Đang tải…" : "Tải thêm"}
              </button>
            ) : null}
          </div>
        </>
      ) : null}
    </section>
  );
}
