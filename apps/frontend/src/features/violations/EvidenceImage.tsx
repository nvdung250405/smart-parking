import { useEffect, useState } from "react";
import { fetchProtectedImageBlob, isApiError } from "../../api/client";
import type { SnapshotMeta } from "../../api/types";
import { isAbortError } from "../../lib/errors";
import { formatLocalTime } from "../../lib/geometry";

export interface EvidenceImageProps {
  snapshot: SnapshotMeta | null;
  alt: string;
}

type EvidenceState =
  | { kind: "empty" }
  | { kind: "deleted_ttl"; deletedAt: string | null }
  | { kind: "deleted_quota"; deletedAt: string | null }
  | { kind: "loading" }
  | { kind: "ready"; objectUrl: string }
  | { kind: "error"; message: string };

export function EvidenceImage({ snapshot, alt }: EvidenceImageProps) {
  const snapshotId = snapshot?.snapshot_id ?? null;
  const storageStatus = snapshot?.storage_status ?? null;
  const imageUrl = snapshot?.image_url ?? null;
  const deletedAt = snapshot?.deleted_at ?? null;
  const [retryCount, setRetryCount] = useState(0);

  const [state, setState] = useState<EvidenceState>(() => {
    if (snapshotId === null) {
      return { kind: "empty" };
    }
    if (storageStatus === "DELETED_TTL") {
      return { kind: "deleted_ttl", deletedAt };
    }
    if (storageStatus === "DELETED_QUOTA") {
      return { kind: "deleted_quota", deletedAt };
    }
    if (imageUrl === null) {
      return { kind: "empty" };
    }
    return { kind: "loading" };
  });

  useEffect(() => {
    if (snapshotId === null) {
      setState({ kind: "empty" });
      return;
    }
    if (storageStatus === "DELETED_TTL") {
      setState({ kind: "deleted_ttl", deletedAt });
      return;
    }
    if (storageStatus === "DELETED_QUOTA") {
      setState({ kind: "deleted_quota", deletedAt });
      return;
    }
    if (imageUrl === null) {
      setState({ kind: "empty" });
      return;
    }

    const controller = new AbortController();
    let createdObjectUrl: string | null = null;
    setState({ kind: "loading" });

    void fetchProtectedImageBlob(imageUrl, controller.signal)
      .then((blob) => {
        if (controller.signal.aborted) {
          return;
        }
        createdObjectUrl = URL.createObjectURL(blob);
        setState({ kind: "ready", objectUrl: createdObjectUrl });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || isAbortError(error)) {
          return;
        }
        if (isApiError(error) && error.status === 410) {
          if (error.errorCode === "SNAPSHOT_EXPIRED_TTL") {
            setState({ kind: "deleted_ttl", deletedAt });
            return;
          }
          if (error.errorCode === "SNAPSHOT_EVICTED_QUOTA") {
            setState({ kind: "deleted_quota", deletedAt });
            return;
          }
        }
        const message = isApiError(error)
          ? error.message
          : "Không thể tải ảnh bằng chứng. Vui lòng thử lại sau.";
        setState({ kind: "error", message });
      });

    return () => {
      controller.abort();
      if (createdObjectUrl !== null) {
        URL.revokeObjectURL(createdObjectUrl);
      }
    };
  }, [snapshotId, storageStatus, imageUrl, deletedAt, retryCount]);

  return (
    <div className="evidence-box">
      <h3 className="evidence-box__title">Ảnh bằng chứng</h3>

      {state.kind === "empty" ? (
        <div className="evidence-box__notice" role="status">
          <p className="evidence-box__notice-title">
            Không có ảnh bằng chứng đính kèm.
          </p>
        </div>
      ) : null}

      {state.kind === "deleted_ttl" ? (
        <div className="evidence-box__notice" role="status">
          <p className="evidence-box__notice-title">
            Ảnh bằng chứng đã tự động xóa theo chính sách lưu trữ (TTL)
          </p>
          {state.deletedAt ? (
            <p className="evidence-box__notice-text">
              Thời điểm xóa: {formatLocalTime(state.deletedAt)}
            </p>
          ) : null}
        </div>
      ) : null}

      {state.kind === "deleted_quota" ? (
        <div className="evidence-box__notice" role="status">
          <p className="evidence-box__notice-title">
            Ảnh bằng chứng đã bị gỡ theo hạn mức dung lượng đĩa FIFO
          </p>
          {state.deletedAt ? (
            <p className="evidence-box__notice-text">
              Thời điểm gỡ: {formatLocalTime(state.deletedAt)}
            </p>
          ) : null}
        </div>
      ) : null}

      {state.kind === "loading" ? (
        <div
          className="evidence-box__frame evidence-box__frame--loading skeleton-block"
          role="status"
          aria-live="polite"
        >
          <span className="evidence-box__loading-text">
            Đang tải ảnh bằng chứng…
          </span>
        </div>
      ) : null}

      {state.kind === "error" ? (
        <div
          className="alert-banner alert-banner--error evidence-box__error"
          role="alert"
        >
          <span>{state.message}</span>
          <button
            type="button"
            className="btn btn--sm"
            onClick={() => {
              setRetryCount((prev) => prev + 1);
            }}
          >
            Thử lại ảnh
          </button>
        </div>
      ) : null}

      {state.kind === "ready" ? (
        <>
          <div className="evidence-box__frame">
            <img
              className="evidence-box__img"
              src={state.objectUrl}
              alt={alt}
              onError={() => {
                setState({
                  kind: "error",
                  message: "Không thể hiển thị ảnh bằng chứng. Vui lòng thử lại.",
                });
              }}
            />
          </div>
          <p className="evidence-box__legend">
            Khung nét đứt vàng: vùng cấm · Khung nét liền đỏ: xe gây vi phạm
          </p>
          {snapshot ? (
            <p className="evidence-box__caption">
              Chụp lúc {formatLocalTime(snapshot.captured_at)} · Hết hạn TTL:{" "}
              {formatLocalTime(snapshot.expires_at)}
            </p>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
