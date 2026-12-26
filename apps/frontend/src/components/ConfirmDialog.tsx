import { AlertTriangle } from "lucide-react";
import { useRef } from "react";
import { Modal } from "./Modal";

export type ConfirmDialogTone = "danger" | "warning" | "info";

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  message: string;
  confirmLabel: string;
  cancelLabel?: string;
  danger?: boolean;
  tone?: ConfirmDialogTone | undefined;
  subject?: string | undefined;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel,
  cancelLabel = "Hủy",
  danger = true,
  tone,
  subject,
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);
  const resolvedTone: ConfirmDialogTone = tone ?? (danger ? "danger" : "warning");
  const trimmedSubject = subject?.trim() ?? "";

  return (
    <Modal
      open={open}
      variant="alertdialog"
      showCloseButton={false}
      busy={busy}
      title={
        <span className="confirm-dialog__title-row">
          <span
            className={`confirm-dialog__icon confirm-dialog__icon--${resolvedTone}`}
            aria-hidden="true"
          >
            <AlertTriangle size={18} aria-hidden="true" />
          </span>
          <span>{title}</span>
        </span>
      }
      description={message}
      initialFocusRef={cancelBtnRef}
      onClose={onCancel}
    >
      {trimmedSubject ? (
        <div
          className={`confirm-dialog__subject confirm-dialog__subject--${resolvedTone}`}
        >
          {trimmedSubject}
        </div>
      ) : null}

      <div className="modal-dialog__actions">
        <button
          ref={cancelBtnRef}
          type="button"
          className="btn"
          disabled={busy}
          onClick={onCancel}
        >
          {cancelLabel}
        </button>
        <button
          type="button"
          className={`btn${danger ? " btn--danger" : " btn--primary"}`}
          disabled={busy}
          onClick={onConfirm}
        >
          {busy ? "Đang xử lý…" : confirmLabel}
        </button>
      </div>
    </Modal>
  );
}
