import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import {
  useEffect,
  useLayoutEffect,
  useRef,
  type ReactNode,
  type RefObject,
} from "react";

export interface ModalProps {
  open: boolean;
  variant?: "dialog" | "alertdialog";
  wide?: boolean;
  busy?: boolean;
  blockEscapeClose?: boolean | undefined;
  showCloseButton?: boolean | undefined;
  title: ReactNode;
  subtitle?: ReactNode;
  headerAccessory?: ReactNode;
  description?: string;
  initialFocusRef?: RefObject<HTMLElement | null>;
  onClose: () => void;
  children: ReactNode;
}

export function Modal({
  open,
  variant = "dialog",
  wide = false,
  busy = false,
  blockEscapeClose = false,
  showCloseButton,
  title,
  subtitle,
  headerAccessory,
  description,
  initialFocusRef,
  onClose,
  children,
}: ModalProps) {
  const contentRef = useRef<HTMLDivElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const wasOpenRef = useRef(false);
  const resolvedShowCloseButton = showCloseButton ?? variant !== "alertdialog";
  const isAlert = variant === "alertdialog";

  const restoreFocus = (): void => {
    const previous = previousFocusRef.current;
    previousFocusRef.current = null;
    if (previous && previous.isConnected) {
      previous.focus();
    }
  };

  useLayoutEffect(() => {
    if (open && !wasOpenRef.current) {
      const active = document.activeElement;
      if (
        active instanceof HTMLElement &&
        !contentRef.current?.contains(active)
      ) {
        previousFocusRef.current = active;
      }
    }
    wasOpenRef.current = open;
  }, [open]);

  useEffect(() => {
    if (!open) {
      restoreFocus();
    }
  }, [open]);

  useEffect(() => {
    return () => {
      restoreFocus();
    };
  }, []);

  return (
    <Dialog.Root
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !busy) {
          onClose();
        }
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay
          className={`modal-backdrop${isAlert ? " modal-backdrop--alert" : ""}`}
        />
        <Dialog.Content
          ref={contentRef}
          className={`modal-dialog${wide ? " modal-dialog--wide" : ""}${isAlert ? " modal-dialog--alert" : ""}`}
          role={variant}
          tabIndex={-1}
          onOpenAutoFocus={(event) => {
            if (initialFocusRef?.current) {
              event.preventDefault();
              initialFocusRef.current.focus();
            } else if (resolvedShowCloseButton && closeBtnRef.current) {
              event.preventDefault();
              closeBtnRef.current.focus();
            }
          }}
          onCloseAutoFocus={(event) => {
            if (previousFocusRef.current?.isConnected) {
              event.preventDefault();
              restoreFocus();
            }
          }}
          onEscapeKeyDown={(event) => {
            if (busy || blockEscapeClose) {
              event.preventDefault();
            }
          }}
          onPointerDownOutside={(event) => {
            if (busy) {
              event.preventDefault();
            }
          }}
          onInteractOutside={(event) => {
            if (busy) {
              event.preventDefault();
            }
          }}
        >
          {headerAccessory || subtitle || resolvedShowCloseButton ? (
            <div className="modal-dialog__header">
              <div className="modal-dialog__header-main">
                <Dialog.Title className="modal-dialog__title">
                  {title}
                </Dialog.Title>
                {subtitle ? (
                  <p className="page-header__subtitle">{subtitle}</p>
                ) : null}
              </div>
              <div className="modal-dialog__header-right">
                {headerAccessory ?? null}
                {resolvedShowCloseButton ? (
                  <button
                    ref={closeBtnRef}
                    type="button"
                    className="modal-dialog__close"
                    aria-label="Đóng hộp thoại"
                    title="Đóng hộp thoại"
                    disabled={busy}
                    onClick={onClose}
                  >
                    <X size={18} aria-hidden="true" />
                  </button>
                ) : null}
              </div>
            </div>
          ) : (
            <Dialog.Title className="modal-dialog__title">{title}</Dialog.Title>
          )}

          {description ? (
            <Dialog.Description className="modal-dialog__message">
              {description}
            </Dialog.Description>
          ) : (
            <Dialog.Description className="sr-only">
              Hộp thoại chi tiết
            </Dialog.Description>
          )}

          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
