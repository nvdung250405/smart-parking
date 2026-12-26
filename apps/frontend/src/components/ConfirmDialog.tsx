import { useRef } from "react";
import { Modal } from "./Modal";

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  message: string;
  confirmLabel: string;
  cancelLabel?: string;
  danger?: boolean;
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
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);

  return (
    <Modal
      open={open}
      variant="alertdialog"
      showCloseButton={false}
      busy={busy}
      title={title}
      description={message}
      initialFocusRef={cancelBtnRef}
      onClose={onCancel}
    >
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
