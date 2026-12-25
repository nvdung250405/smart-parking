import { useEffect, useId, useRef, useState } from "react";
import {
  getViolation,
  isApiError,
  updateViolationStatus,
} from "../../api/client";
import type {
  TerminationReason,
  ViolationResponse,
  ViolationStatusUpdate,
} from "../../api/types";
import { ViolationStatusBadge } from "../../components/StatusBadge";
import { isAbortError } from "../../lib/errors";
import { useModalFocusTrap } from "../../lib/focusTrap";
import { formatDuration, formatLocalTime } from "../../lib/geometry";
import { EvidenceImage } from "./EvidenceImage";

export interface ViolationDetailModalProps {
  violation: ViolationResponse;
  onClose: () => void;
  onUpdated: (updated: ViolationResponse) => void;
}

export function formatTerminationReason(
  reason: TerminationReason | null,
): string {
  switch (reason) {
    case "VEHICLE_LEFT":
      return "Xe rời vùng";
    case "CAMERA_OFFLINE":
      return "Mất tín hiệu camera";
    case null:
      return "—";
  }
}

export function ViolationDetailModal({
  violation,
  onClose,
  onUpdated,
}: ViolationDetailModalProps) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const [submittingStatus, setSubmittingStatus] =
    useState<ViolationStatusUpdate | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useModalFocusTrap(true, dialogRef, closeBtnRef);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape" && submittingStatus === null) {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [onClose, submittingStatus]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setSubmittingStatus(null);
    setErrorMessage(null);
  }, [violation.violation_id]);

  const handleTransition = async (
    nextStatus: ViolationStatusUpdate,
  ): Promise<void> => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setSubmittingStatus(nextStatus);
    setErrorMessage(null);

    try {
      const updated = await updateViolationStatus(
        violation.violation_id,
        { status: nextStatus },
        controller.signal,
      );
      if (controller.signal.aborted) {
        return;
      }
      onUpdated(updated);
    } catch (error: unknown) {
      if (controller.signal.aborted || isAbortError(error)) {
        return;
      }
      if (isApiError(error)) {
        if (error.status === 409 && error.errorCode === "INVALID_STATUS_TRANSITION") {
          setErrorMessage(
            `Không thể chuyển trạng thái vi phạm: ${error.message}`,
          );
          try {
            const fresh = await getViolation(
              violation.violation_id,
              controller.signal,
            );
            if (!controller.signal.aborted) {
              onUpdated(fresh);
            }
          } catch {
            // Keep the conflict error visible if refresh fails.
          }
        } else {
          setErrorMessage(error.message);
        }
      } else {
        setErrorMessage("Không thể cập nhật trạng thái vi phạm. Vui lòng thử lại.");
      }
    } finally {
      if (!controller.signal.aborted) {
        setSubmittingStatus(null);
      }
    }
  };

  const isBusy = submittingStatus !== null;

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget && !isBusy) {
          onClose();
        }
      }}
    >
      <div
        ref={dialogRef}
        className="modal-dialog modal-dialog--wide"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
      >
        <div className="violation-modal__header">
          <div>
            <h2 id={titleId} className="modal-dialog__title">
              Chi tiết vi phạm — {violation.zone_label_snapshot}
            </h2>
            <p className="page-header__subtitle">
              Camera: {violation.camera_name_snapshot}
            </p>
          </div>
          <ViolationStatusBadge status={violation.status} />
        </div>

        {errorMessage ? (
          <div className="alert-banner alert-banner--error" role="alert">
            {errorMessage}
          </div>
        ) : null}

        <dl className="violation-meta-grid">
          <div className="violation-meta-item">
            <dt>Camera</dt>
            <dd>{violation.camera_name_snapshot}</dd>
          </div>
          <div className="violation-meta-item">
            <dt>Vùng cấm</dt>
            <dd>{violation.zone_label_snapshot}</dd>
          </div>
          <div className="violation-meta-item">
            <dt>Bắt đầu</dt>
            <dd>{formatLocalTime(violation.started_at)}</dd>
          </div>
          <div className="violation-meta-item">
            <dt>Phát hiện lúc</dt>
            <dd>{formatLocalTime(violation.detected_at)}</dd>
          </div>
          <div className="violation-meta-item">
            <dt>Kết thúc</dt>
            <dd>
              {violation.ended_at
                ? formatLocalTime(violation.ended_at)
                : "Đang diễn ra"}
            </dd>
          </div>
          <div className="violation-meta-item">
            <dt>Lý do kết thúc</dt>
            <dd>{formatTerminationReason(violation.termination_reason)}</dd>
          </div>
          <div className="violation-meta-item">
            <dt>Thời lượng</dt>
            <dd>{formatDuration(violation.duration_sec)}</dd>
          </div>
          <div className="violation-meta-item">
            <dt>Mã vi phạm</dt>
            <dd className="mono">{violation.violation_id}</dd>
          </div>
          <div className="violation-meta-item">
            <dt>Xác nhận lúc</dt>
            <dd>{formatLocalTime(violation.acknowledged_at)}</dd>
          </div>
          <div className="violation-meta-item">
            <dt>Đóng lúc</dt>
            <dd>{formatLocalTime(violation.resolved_at)}</dd>
          </div>
        </dl>

        <EvidenceImage
          snapshot={violation.snapshot}
          alt={`Ảnh bằng chứng vi phạm tại ${violation.camera_name_snapshot} - ${violation.zone_label_snapshot}`}
        />

        {violation.status === "RESOLVED" ? (
          <div className="alert-banner alert-banner--info" role="status">
            Vi phạm đã được đóng.
          </div>
        ) : null}

        <div className="violation-modal__actions">
          <div className="violation-modal__status-buttons">
            {violation.status === "OPEN" ? (
              <>
                <button
                  type="button"
                  className="btn btn--primary"
                  disabled={isBusy}
                  onClick={() => {
                    void handleTransition("ACKNOWLEDGED");
                  }}
                >
                  {submittingStatus === "ACKNOWLEDGED"
                    ? "Đang xác nhận…"
                    : "Xác nhận"}
                </button>
                <button
                  type="button"
                  className="btn"
                  disabled={isBusy}
                  onClick={() => {
                    void handleTransition("RESOLVED");
                  }}
                >
                  {submittingStatus === "RESOLVED" ? "Đang đóng…" : "Đóng"}
                </button>
              </>
            ) : null}

            {violation.status === "ACKNOWLEDGED" ? (
              <button
                type="button"
                className="btn btn--primary"
                disabled={isBusy}
                onClick={() => {
                  void handleTransition("RESOLVED");
                }}
              >
                {submittingStatus === "RESOLVED" ? "Đang đóng…" : "Đóng"}
              </button>
            ) : null}
          </div>

          <button
            ref={closeBtnRef}
            type="button"
            className="btn"
            disabled={isBusy}
            onClick={onClose}
          >
            Thoát
          </button>
        </div>
      </div>
    </div>
  );
}
