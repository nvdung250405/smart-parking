import { CheckCircle2, Copy } from "lucide-react";
import { useEffect, useRef, useState } from "react";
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
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Modal } from "../../components/Modal";
import { ViolationStatusBadge } from "../../components/StatusBadge";
import { useToast } from "../../components/ToastProvider";
import { isAbortError } from "../../lib/errors";
import { formatDuration, formatLocalTime } from "../../lib/format";
import { EvidenceImage } from "./EvidenceImage";
import "./violations.css";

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
  const { showToast } = useToast();
  const abortRef = useRef<AbortController | null>(null);
  const [submittingStatus, setSubmittingStatus] =
    useState<ViolationStatusUpdate | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [confirmResolveOpen, setConfirmResolveOpen] = useState(false);
  const [lightboxOpen, setLightboxOpen] = useState(false);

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
    setConfirmResolveOpen(false);
    setLightboxOpen(false);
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
      showToast({
        tone: "success",
        message:
          nextStatus === "ACKNOWLEDGED"
            ? "Đã xác nhận vi phạm."
            : "Đã đánh dấu vi phạm đã xử lý.",
      });
    } catch (error: unknown) {
      if (controller.signal.aborted || isAbortError(error)) {
        return;
      }
      if (isApiError(error)) {
        if (
          error.status === 409 &&
          error.errorCode === "INVALID_STATUS_TRANSITION"
        ) {
          setErrorMessage(
            `Không thể chuyển trạng thái vi phạm: ${error.message}`,
          );
          try {
            const fresh = await getViolation(
              violation.violation_id,
              controller.signal,
            );
            if (!controller.signal.aborted) {
              if (fresh.status === "RESOLVED") {
                setErrorMessage(
                  "Trạng thái vi phạm đã được cập nhật từ phiên khác và vừa được đồng bộ lại.",
                );
              }
              onUpdated(fresh);
            }
          } catch {
            // Keep the conflict error visible if refresh fails.
          }
        } else {
          setErrorMessage(error.message);
        }
      } else {
        setErrorMessage(
          "Không thể cập nhật trạng thái vi phạm. Vui lòng thử lại.",
        );
      }
    } finally {
      if (!controller.signal.aborted) {
        setSubmittingStatus(null);
      }
    }
  };

  const handleCopyId = async (): Promise<void> => {
    try {
      await navigator.clipboard?.writeText(violation.violation_id);
      showToast({
        tone: "success",
        message: "Đã sao chép mã vi phạm.",
      });
    } catch {
      showToast({
        tone: "warning",
        message: "Không thể sao chép tự động. Vui lòng chọn và sao chép thủ công.",
      });
    }
  };

  const isBusy = submittingStatus !== null;
  const isVehicleStillPresent = violation.ended_at === null;

  return (
    <>
      <Modal
        open
        variant="dialog"
        wide
        busy={isBusy}
        blockEscapeClose={lightboxOpen || confirmResolveOpen}
        title={
          <>
            Chi tiết vi phạm — <span>{violation.zone_label_snapshot}</span>
          </>
        }
        subtitle={
          <>
            Camera: <span>{violation.camera_name_snapshot}</span>
          </>
        }
        onClose={onClose}
      >
        {errorMessage ? (
          <div className="alert-banner alert-banner--error" role="alert">
            {errorMessage}
          </div>
        ) : null}

        <div className="violation-modal__body">
          <div className="violation-modal__evidence-col">
            <EvidenceImage
              snapshot={violation.snapshot}
              alt={`Ảnh bằng chứng vi phạm tại ${violation.camera_name_snapshot} - ${violation.zone_label_snapshot}`}
              onLightboxOpenChange={setLightboxOpen}
            />
          </div>

          <div className="violation-modal__meta-col">
            <dl className="violation-meta-grid">
              <div className="violation-meta-item">
                <dt>Trạng thái</dt>
                <dd>
                  <ViolationStatusBadge status={violation.status} />
                </dd>
              </div>
              <div className="violation-meta-item">
                <dt>Thời lượng</dt>
                <dd className="tabular-nums">
                  {formatDuration(violation.duration_sec)}
                </dd>
              </div>
              <div className="violation-meta-item">
                <dt>Bắt đầu</dt>
                <dd className="tabular-nums">
                  {formatLocalTime(violation.started_at)}
                </dd>
              </div>
              <div className="violation-meta-item">
                <dt>Phát hiện lúc</dt>
                <dd className="tabular-nums">
                  {formatLocalTime(violation.detected_at)}
                </dd>
              </div>
              <div className="violation-meta-item">
                <dt>Kết thúc</dt>
                <dd className="tabular-nums">
                  {violation.ended_at
                    ? formatLocalTime(violation.ended_at)
                    : "Đang diễn ra"}
                </dd>
              </div>
              <div className="violation-meta-item">
                <dt>Lý do kết thúc</dt>
                <dd>{formatTerminationReason(violation.termination_reason)}</dd>
              </div>
              {violation.acknowledged_at !== null ? (
                <div className="violation-meta-item">
                  <dt>Xác nhận lúc</dt>
                  <dd className="tabular-nums">
                    {formatLocalTime(violation.acknowledged_at)}
                  </dd>
                </div>
              ) : null}
              {violation.resolved_at !== null ? (
                <div className="violation-meta-item">
                  <dt>Đóng lúc</dt>
                  <dd className="tabular-nums">
                    {formatLocalTime(violation.resolved_at)}
                  </dd>
                </div>
              ) : null}
              <div className="violation-meta-item violation-meta-item--full">
                <dt>Mã vi phạm</dt>
                <dd className="violation-id-row">
                  <span className="mono violation-id-row__text">
                    {violation.violation_id}
                  </span>
                  <button
                    type="button"
                    className="btn btn--sm violation-id-row__copy"
                    aria-label="Sao chép mã vi phạm"
                    title="Sao chép mã vi phạm"
                    onClick={() => {
                      void handleCopyId();
                    }}
                  >
                    <Copy size={13} aria-hidden="true" />
                  </button>
                </dd>
              </div>
            </dl>

            {violation.status === "RESOLVED" && errorMessage === null ? (
              <div className="alert-banner alert-banner--info" role="status">
                Vi phạm đã được đóng.
              </div>
            ) : null}
          </div>
        </div>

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
                  : "Xác nhận đã thấy"}
              </button>
              <button
                type="button"
                className="btn"
                disabled={isBusy}
                onClick={() => {
                  setConfirmResolveOpen(true);
                }}
              >
                <CheckCircle2 size={15} aria-hidden="true" />
                <span>
                  {submittingStatus === "RESOLVED"
                    ? "Đang xử lý…"
                    : "Đánh dấu đã xử lý"}
                </span>
              </button>
            </>
          ) : null}

          {violation.status === "ACKNOWLEDGED" ? (
            <button
              type="button"
              className="btn btn--primary"
              disabled={isBusy}
              onClick={() => {
                setConfirmResolveOpen(true);
              }}
            >
              <CheckCircle2 size={15} aria-hidden="true" />
              <span>
                {submittingStatus === "RESOLVED"
                  ? "Đang xử lý…"
                  : "Đánh dấu đã xử lý"}
              </span>
            </button>
          ) : null}
        </div>

        <button
          type="button"
          className="btn"
          disabled={isBusy}
          onClick={onClose}
        >
          Đóng cửa sổ
        </button>
      </div>
      </Modal>

      <ConfirmDialog
        open={confirmResolveOpen}
        title={
          isVehicleStillPresent
            ? "Xe vẫn đang trong vùng cấm — Vẫn đánh dấu đã xử lý?"
            : "Xác nhận đã xử lý vi phạm?"
        }
        message={
          isVehicleStillPresent
            ? 'Xe vẫn đang hiện diện trong vùng cấm. Đánh dấu Đã xử lý lúc này sẽ không phát cảnh báo mới cho đợt dừng này trừ khi xe rời đi rồi quay lại — bạn có chắc chắn (hoặc nên dùng "Xác nhận đã thấy")?'
            : "Đánh dấu vi phạm này đã xử lý? Trạng thái đã xử lý không thể hoàn tác."
        }
        subject={`${violation.camera_name_snapshot} · ${violation.zone_label_snapshot}`}
        tone="warning"
        confirmLabel="Đánh dấu đã xử lý"
        cancelLabel="Hủy"
        danger={isVehicleStillPresent}
        busy={submittingStatus === "RESOLVED"}
        onCancel={() => {
          if (!isBusy) {
            setConfirmResolveOpen(false);
          }
        }}
        onConfirm={() => {
          void handleTransition("RESOLVED").finally(() => {
            setConfirmResolveOpen(false);
          });
        }}
      />
    </>
  );
}
