import { useCallback, useEffect, useRef, useState } from "react";
import { isApiError, listCameras, listViolations } from "../../api/client";
import type {
  CameraResponse,
  ViolationResponse,
  ViolationStatus,
} from "../../api/types";
import { StatePanel } from "../../components/StatePanel";
import { ViolationStatusBadge } from "../../components/StatusBadge";
import { isAbortError } from "../../lib/errors";
import {
  formatDuration,
  formatLocalTime,
  toUtcSecondIso,
} from "../../lib/geometry";
import {
  ViolationDetailModal,
  formatTerminationReason,
} from "./ViolationDetailModal";
import "./violations.css";

interface ViolationsFilter {
  cameraId: string;
  status: "" | ViolationStatus;
  fromLocal: string;
  toLocal: string;
}

const INITIAL_FILTER: ViolationsFilter = {
  cameraId: "",
  status: "",
  fromLocal: "",
  toLocal: "",
};

const PAGE_LIMIT = 20;

function buildViolationQuery(
  filter: ViolationsFilter,
  cursor?: string,
): {
  cameraId?: string;
  status?: ViolationStatus;
  from?: string;
  to?: string;
  limit: number;
  cursor?: string;
} {
  const query: {
    cameraId?: string;
    status?: ViolationStatus;
    from?: string;
    to?: string;
    limit: number;
    cursor?: string;
  } = {
    limit: PAGE_LIMIT,
  };
  if (filter.cameraId) {
    query.cameraId = filter.cameraId;
  }
  if (filter.status) {
    query.status = filter.status;
  }
  const fromIso = toUtcSecondIso(filter.fromLocal);
  if (fromIso) {
    query.from = fromIso;
  }
  const toIso = toUtcSecondIso(filter.toLocal);
  if (toIso) {
    query.to = toIso;
  }
  if (cursor) {
    query.cursor = cursor;
  }
  return query;
}

export function ViolationsPage() {
  const [cameras, setCameras] = useState<CameraResponse[]>([]);
  const [filter, setFilter] = useState<ViolationsFilter>(INITIAL_FILTER);
  const [items, setItems] = useState<ViolationResponse[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);
  const [selectedViolation, setSelectedViolation] =
    useState<ViolationResponse | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const listAbortRef = useRef<AbortController | null>(null);
  const moreAbortRef = useRef<AbortController | null>(null);

  const dateRangeInvalid =
    Boolean(filter.fromLocal) &&
    Boolean(filter.toLocal) &&
    filter.fromLocal > filter.toLocal;

  useEffect(() => {
    const controller = new AbortController();
    void listCameras({}, controller.signal)
      .then((response) => {
        if (!controller.signal.aborted) {
          setCameras(response.items);
        }
      })
      .catch(() => {
        // Keep filter dropdown usable with "Tất cả" even if cameras fail to load.
      });
    return () => {
      controller.abort();
    };
  }, []);

  useEffect(() => {
    listAbortRef.current?.abort();
    moreAbortRef.current?.abort();
    setLoadingMore(false);
    setLoadMoreError(null);

    if (dateRangeInvalid) {
      setLoading(false);
      setErrorMessage(null);
      return;
    }

    const controller = new AbortController();
    listAbortRef.current = controller;

    setLoading(true);
    setErrorMessage(null);

    const query = buildViolationQuery(filter);

    void listViolations(query, controller.signal)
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
            : "Không thể tải danh sách vi phạm. Vui lòng thử lại.",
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
  }, [dateRangeInvalid, filter, reloadToken]);

  const handleLoadMore = useCallback(() => {
    if (!hasMore || !nextCursor || loadingMore) {
      return;
    }
    moreAbortRef.current?.abort();
    const controller = new AbortController();
    moreAbortRef.current = controller;

    setLoadingMore(true);
    setLoadMoreError(null);

    const query = buildViolationQuery(filter, nextCursor);

    void listViolations(query, controller.signal)
      .then((response) => {
        if (controller.signal.aborted) {
          return;
        }
        setItems((prev) => {
          const seen = new Set(prev.map((item) => item.violation_id));
          const merged = [...prev];
          for (const item of response.items) {
            if (!seen.has(item.violation_id)) {
              merged.push(item);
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
            : "Không thể tải thêm vi phạm. Vui lòng thử lại.",
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingMore(false);
        }
      });
  }, [filter, hasMore, loadingMore, nextCursor]);

  const handleViolationUpdated = useCallback((updated: ViolationResponse) => {
    setItems((prev) =>
      prev.map((item) =>
        item.violation_id === updated.violation_id ? updated : item,
      ),
    );
    setSelectedViolation((prev) =>
      prev && prev.violation_id === updated.violation_id ? updated : prev,
    );
  }, []);

  const handleResetFilters = (): void => {
    setFilter(INITIAL_FILTER);
  };

  return (
    <div className="violations-page">
      <header className="page-header">
        <div>
          <h1 className="page-header__title">Vi phạm đỗ sai</h1>
          <p className="page-header__subtitle">
            Tra cứu lịch sử vi phạm, xem ảnh bằng chứng đã ẩn danh và cập nhật
            trạng thái xử lý.
          </p>
        </div>
        <button
          type="button"
          className="btn"
          onClick={() => {
            setReloadToken((n) => n + 1);
          }}
          disabled={loading || dateRangeInvalid}
        >
          Làm mới
        </button>
      </header>

      <section className="card card--compact" aria-label="Bộ lọc vi phạm">
        <div className="violations-filters">
          <div className="field-group">
            <label className="field-label" htmlFor="filter-camera">
              Camera
            </label>
            <select
              id="filter-camera"
              className="field-select"
              value={filter.cameraId}
              onChange={(event) => {
                setFilter((prev) => ({
                  ...prev,
                  cameraId: event.target.value,
                }));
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
            <label className="field-label" htmlFor="filter-status">
              Trạng thái
            </label>
            <select
              id="filter-status"
              className="field-select"
              value={filter.status}
              onChange={(event) => {
                setFilter((prev) => ({
                  ...prev,
                  status: event.target.value as "" | ViolationStatus,
                }));
              }}
            >
              <option value="">Tất cả</option>
              <option value="OPEN">Mở (OPEN)</option>
              <option value="ACKNOWLEDGED">Đã xác nhận (ACKNOWLEDGED)</option>
              <option value="RESOLVED">Đã đóng (RESOLVED)</option>
            </select>
          </div>

          <div className="field-group">
            <label className="field-label" htmlFor="filter-from">
              Từ thời điểm
            </label>
            <input
              id="filter-from"
              type="datetime-local"
              className="field-input"
              value={filter.fromLocal}
              aria-invalid={dateRangeInvalid}
              onChange={(event) => {
                setFilter((prev) => ({
                  ...prev,
                  fromLocal: event.target.value,
                }));
              }}
            />
          </div>

          <div className="field-group">
            <label className="field-label" htmlFor="filter-to">
              Đến thời điểm
            </label>
            <input
              id="filter-to"
              type="datetime-local"
              className="field-input"
              value={filter.toLocal}
              aria-invalid={dateRangeInvalid}
              onChange={(event) => {
                setFilter((prev) => ({
                  ...prev,
                  toLocal: event.target.value,
                }));
              }}
            />
          </div>

          <button
            type="button"
            className="btn"
            onClick={handleResetFilters}
          >
            Xóa bộ lọc
          </button>
        </div>

        {dateRangeInvalid ? (
          <div
            className="alert-banner alert-banner--warning violations-filters__warning"
            role="alert"
          >
            Khoảng thời gian không hợp lệ: &ldquo;Từ thời điểm&rdquo; không được
            lớn hơn &ldquo;Đến thời điểm&rdquo;.
          </div>
        ) : null}
      </section>

      {loading ? (
        <section
          className="card"
          aria-busy="true"
          aria-label="Đang tải danh sách vi phạm"
        >
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Camera</th>
                  <th scope="col">Vùng cấm</th>
                  <th scope="col">Bắt đầu</th>
                  <th scope="col">Kết thúc</th>
                  <th scope="col">Lý do kết thúc</th>
                  <th scope="col">Thời lượng</th>
                  <th scope="col">Trạng thái</th>
                  <th scope="col">Chi tiết</th>
                </tr>
              </thead>
              <tbody>
                {[0, 1, 2, 3, 4].map((rowIndex) => (
                  <tr key={rowIndex}>
                    <td>
                      <div className="skeleton-block violations-skeleton-cell" />
                    </td>
                    <td>
                      <div className="skeleton-block violations-skeleton-cell violations-skeleton-cell--sm" />
                    </td>
                    <td>
                      <div className="skeleton-block violations-skeleton-cell" />
                    </td>
                    <td>
                      <div className="skeleton-block violations-skeleton-cell" />
                    </td>
                    <td>
                      <div className="skeleton-block violations-skeleton-cell" />
                    </td>
                    <td>
                      <div className="skeleton-block violations-skeleton-cell violations-skeleton-cell--sm" />
                    </td>
                    <td>
                      <div className="skeleton-block violations-skeleton-cell violations-skeleton-cell--sm" />
                    </td>
                    <td>
                      <div className="skeleton-block violations-skeleton-cell violations-skeleton-cell--sm" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      {!loading && errorMessage ? (
        <StatePanel
          variant="error"
          title="Không thể tải dữ liệu vi phạm"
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

      {!loading && !errorMessage && !dateRangeInvalid && items.length === 0 ? (
        <StatePanel
          variant="empty"
          title="Không có vi phạm phù hợp"
          description="Không tìm thấy bản ghi vi phạm nào khớp với bộ lọc hiện tại."
        />
      ) : null}

      {!loading && !errorMessage && items.length > 0 ? (
        <section
          className={`card${dateRangeInvalid ? " violations-table--stale" : ""}`}
          aria-label="Lịch sử vi phạm"
          aria-disabled={dateRangeInvalid ? "true" : undefined}
          inert={dateRangeInvalid}
        >
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Camera</th>
                  <th scope="col">Vùng cấm</th>
                  <th scope="col">Bắt đầu</th>
                  <th scope="col">Kết thúc</th>
                  <th scope="col">Lý do kết thúc</th>
                  <th scope="col">Thời lượng</th>
                  <th scope="col">Trạng thái</th>
                  <th scope="col">Chi tiết</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => {
                  const isSelected =
                    selectedViolation?.violation_id === item.violation_id;
                  return (
                    <tr
                      key={item.violation_id}
                      className={`violations-row${isSelected ? " violations-row--selected" : ""}`}
                      onClick={() => {
                        if (window.getSelection()?.toString()) {
                          return;
                        }
                        setSelectedViolation(item);
                      }}
                    >
                      <td>{item.camera_name_snapshot}</td>
                      <td>{item.zone_label_snapshot}</td>
                      <td>{formatLocalTime(item.started_at)}</td>
                      <td>
                        {item.ended_at
                          ? formatLocalTime(item.ended_at)
                          : "Đang diễn ra"}
                      </td>
                      <td>{formatTerminationReason(item.termination_reason)}</td>
                      <td>{formatDuration(item.duration_sec)}</td>
                      <td>
                        <ViolationStatusBadge status={item.status} />
                      </td>
                      <td>
                        <button
                          type="button"
                          className="btn btn--sm"
                          onClick={(event) => {
                            event.stopPropagation();
                            setSelectedViolation(item);
                          }}
                        >
                          Xem chi tiết
                        </button>
                      </td>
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

          <div className="violations-pagination">
            <span className="violations-pagination__count">
              Đang hiển thị {items.length} vi phạm
            </span>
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
        </section>
      ) : null}

      {selectedViolation ? (
        <ViolationDetailModal
          violation={selectedViolation}
          onClose={() => {
            setSelectedViolation(null);
          }}
          onUpdated={handleViolationUpdated}
        />
      ) : null}
    </div>
  );
}
