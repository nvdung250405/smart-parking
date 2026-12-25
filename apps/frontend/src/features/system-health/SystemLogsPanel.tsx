import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { isApiError, listSystemLogs } from "../../api/client";
import type {
  CameraLogEventType,
  CameraResponse,
  CameraStatusLogItem,
} from "../../api/types";
import { StatePanel } from "../../components/StatePanel";
import { ConnectivityBadge } from "../../components/StatusBadge";
import { isAbortError } from "../../lib/errors";
import { formatLocalTime } from "../../lib/geometry";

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
  CONNECTIVITY_CHANGE: "Đổi kết nối (CONNECTIVITY_CHANGE)",
  STREAM_ERROR: "Lỗi luồng (STREAM_ERROR)",
  WORKER_RESTART: "Khởi động lại AI (WORKER_RESTART)",
  EOF_LOOP_RESET: "Lặp lại video (EOF_LOOP_RESET)",
};

export function SystemLogsPanel({ cameras }: SystemLogsPanelProps) {
  const [cameraId, setCameraId] = useState("");
  const [eventType, setEventType] = useState<"" | CameraLogEventType>("");
  const [items, setItems] = useState<CameraStatusLogItem[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const listAbortRef = useRef<AbortController | null>(null);
  const moreAbortRef = useRef<AbortController | null>(null);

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

  useEffect(() => {
    listAbortRef.current?.abort();
    moreAbortRef.current?.abort();
    setLoadingMore(false);
    setLoadMoreError(null);

    const controller = new AbortController();
    listAbortRef.current = controller;

    setLoading(true);
    setErrorMessage(null);

    const query: {
      cameraId?: string;
      eventType?: CameraLogEventType;
      limit: number;
    } = { limit: LOG_PAGE_LIMIT };
    if (cameraId) {
      query.cameraId = cameraId;
    }
    if (eventType) {
      query.eventType = eventType;
    }

    void listSystemLogs(query, controller.signal)
      .then((response) => {
        if (controller.signal.aborted) {
          return;
        }
        setItems(response.items);
        setNextCursor(response.pagination.next_cursor);
        setHasMore(response.pagination.has_more);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || isAbortError(error)) {
          return;
        }
        setErrorMessage(
          isApiError(error)
            ? error.message
            : "Không thể tải nhật ký hệ thống.",
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => {
      controller.abort();
      moreAbortRef.current?.abort();
    };
  }, [cameraId, eventType, reloadToken]);

  const handleLoadMore = useCallback(() => {
    if (!hasMore || !nextCursor || loadingMore) {
      return;
    }
    moreAbortRef.current?.abort();
    const controller = new AbortController();
    moreAbortRef.current = controller;

    setLoadingMore(true);
    setLoadMoreError(null);

    const query: {
      cameraId?: string;
      eventType?: CameraLogEventType;
      limit: number;
      cursor: string;
    } = { limit: LOG_PAGE_LIMIT, cursor: nextCursor };
    if (cameraId) {
      query.cameraId = cameraId;
    }
    if (eventType) {
      query.eventType = eventType;
    }

    void listSystemLogs(query, controller.signal)
      .then((response) => {
        if (controller.signal.aborted) {
          return;
        }
        setItems((prev) => {
          const seen = new Set(prev.map((entry) => entry.log_id));
          const merged = [...prev];
          for (const entry of response.items) {
            if (!seen.has(entry.log_id)) {
              merged.push(entry);
            }
          }
          return merged;
        });
        setNextCursor(response.pagination.next_cursor);
        setHasMore(response.pagination.has_more);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || isAbortError(error)) {
          return;
        }
        setLoadMoreError(
          isApiError(error)
            ? error.message
            : "Không thể tải thêm nhật ký hệ thống.",
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingMore(false);
        }
      });
  }, [cameraId, eventType, hasMore, loadingMore, nextCursor]);

  return (
    <section className="card" aria-label="Nhật ký hệ thống và camera">
      <div className="section-header">
        <div>
          <h2 className="section-header__title">Nhật ký sự kiện</h2>
          <p className="section-header__subtitle">
            Theo dõi thay đổi kết nối camera, lỗi luồng video và khởi động lại
            worker AI.
          </p>
        </div>
        <button
          type="button"
          className="btn"
          disabled={loading}
          onClick={() => {
            setReloadToken((n) => n + 1);
          }}
        >
          Làm mới nhật ký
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
              <option key={option} value={option}>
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
              onClick={() => {
                setReloadToken((n) => n + 1);
              }}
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
                      <td>{formatLocalTime(entry.occurred_at)}</td>
                      <td>{camLabel}</td>
                      <td>{EVENT_TYPE_LABELS[entry.event_type]}</td>
                      <td>
                        {entry.new_connectivity ? (
                          <span
                            style={{
                              display: "inline-flex",
                              alignItems: "center",
                              gap: "var(--space-1)",
                            }}
                          >
                            {entry.previous_connectivity ? (
                              <>
                                <ConnectivityBadge
                                  connectivity={entry.previous_connectivity}
                                />
                                <span aria-hidden="true">→</span>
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
              className="alert-banner alert-banner--error"
              role="alert"
              style={{ marginTop: "var(--space-3)" }}
            >
              {loadMoreError}
            </div>
          ) : null}

          <div className="logs-pagination">
            <span className="field-hint">Đang hiển thị {items.length} sự kiện</span>
            {hasMore && nextCursor ? (
              <button
                type="button"
                className="btn"
                disabled={loadingMore}
                onClick={handleLoadMore}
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
