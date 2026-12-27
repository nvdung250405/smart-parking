import * as Dialog from "@radix-ui/react-dialog";
import { Maximize2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { fetchProtectedImageBlob, isApiError } from "../../api/client";
import type { SnapshotMeta } from "../../api/types";
import { isAbortError } from "../../lib/errors";
import { formatLocalTime } from "../../lib/format";

export interface EvidenceImageProps {
  snapshot: SnapshotMeta | null;
  alt: string;
  onLightboxOpenChange?: ((open: boolean) => void) | undefined;
}

type EvidenceState =
  | { kind: "empty" }
  | { kind: "deleted_ttl"; deletedAt: string | null }
  | { kind: "deleted_quota"; deletedAt: string | null }
  | { kind: "loading" }
  | { kind: "ready"; objectUrl: string }
  | { kind: "error"; message: string };

export function EvidenceImage({
  snapshot,
  alt,
  onLightboxOpenChange,
}: EvidenceImageProps) {
  const snapshotId = snapshot?.snapshot_id ?? null;
  const storageStatus = snapshot?.storage_status ?? null;
  const imageUrl = snapshot?.image_url ?? null;
  const deletedAt = snapshot?.deleted_at ?? null;
  const [retryCount, setRetryCount] = useState(0);
  const [lightboxOpen, setLightboxOpen] = useState(false);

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

  useEffect(() => {
    setLightboxOpen(false);
  }, [snapshotId, imageUrl]);

  useEffect(() => {
    onLightboxOpenChange?.(lightboxOpen);
    return () => {
      if (lightboxOpen) {
        onLightboxOpenChange?.(false);
      }
    };
  }, [lightboxOpen, onLightboxOpenChange]);

  useEffect(() => {
    if (!lightboxOpen) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key !== "Escape" || event.isComposing) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      setLightboxOpen(false);
    };
    window.addEventListener("keydown", handleKeyDown, { capture: true });
    return () => {
      window.removeEventListener("keydown", handleKeyDown, { capture: true });
    };
  }, [lightboxOpen]);

  return (
    <div className="evidence-box">
      <div className="evidence-box__header">
        <h3 className="evidence-box__title">Ảnh bằng chứng</h3>
        {state.kind === "ready" ? (
          <button
            type="button"
            className="btn btn--sm"
            onClick={() => {
              setLightboxOpen(true);
            }}
          >
            <Maximize2 size={14} aria-hidden="true" />
            <span>Phóng to ảnh</span>
          </button>
        ) : null}
      </div>

      {state.kind === "empty" ? (
        <div className="evidence-box__notice" role="status">
          <p className="evidence-box__notice-title">
            Không có ảnh bằng chứng đính kèm.
          </p>
        </div>
      ) : null}

      {state.kind === "deleted_ttl" ? (
        <div className="evidence-box__notice" role="status">
          <p
            className="evidence-box__notice-title"
            title="Đã hết thời hạn lưu trữ (TTL)"
          >
            Ảnh bằng chứng đã tự động xóa do hết thời hạn lưu trữ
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
          <p
            className="evidence-box__notice-title"
            title="Đã thu hồi theo cơ chế FIFO"
          >
            Ảnh bằng chứng cũ đã được xóa tự động do đầy dung lượng lưu trữ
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
            <button
              type="button"
              className="evidence-box__zoom-trigger"
              aria-label="Phóng to ảnh bằng chứng"
              onClick={() => {
                setLightboxOpen(true);
              }}
            >
              <img
                className="evidence-box__img"
                src={state.objectUrl}
                alt={alt}
                decoding="async"
                onError={() => {
                  setState({
                    kind: "error",
                    message:
                      "Không thể hiển thị ảnh bằng chứng. Vui lòng thử lại.",
                  });
                }}
              />
            </button>
          </div>
          <p className="evidence-box__legend">
            Khung nét đứt vàng: vùng cấm · Khung nét liền đỏ: xe gây vi phạm
          </p>
          {snapshot ? (
            <p className="evidence-box__caption tabular-nums">
              Chụp lúc {formatLocalTime(snapshot.captured_at)} · Tự động xóa
              sau: {formatLocalTime(snapshot.expires_at)}
            </p>
          ) : null}

          <Dialog.Root open={lightboxOpen} onOpenChange={setLightboxOpen}>
            <Dialog.Portal>
              <Dialog.Overlay className="evidence-lightbox__backdrop" />
              <Dialog.Content
                className="evidence-lightbox__content"
                data-testid="evidence-lightbox"
                aria-label="Xem ảnh bằng chứng phóng to"
                onEscapeKeyDown={(event) => {
                  event.stopPropagation();
                }}
              >
                <Dialog.Title className="sr-only">
                  Ảnh bằng chứng phóng to
                </Dialog.Title>
                <Dialog.Description className="sr-only">
                  {alt}
                </Dialog.Description>
                <button
                  type="button"
                  className="evidence-lightbox__close"
                  aria-label="Đóng phóng to ảnh"
                  title="Đóng phóng to ảnh"
                  onClick={() => {
                    setLightboxOpen(false);
                  }}
                >
                  <X size={20} aria-hidden="true" />
                </button>
                <img
                  className="evidence-lightbox__img"
                  src={state.objectUrl}
                  alt={alt}
                  decoding="async"
                />
                <p className="evidence-lightbox__legend">
                  Khung nét đứt vàng: vùng cấm · Khung nét liền đỏ: xe gây vi phạm
                </p>
              </Dialog.Content>
            </Dialog.Portal>
          </Dialog.Root>
        </>
      ) : null}
    </div>
  );
}
