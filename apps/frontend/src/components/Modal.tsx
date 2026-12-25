import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useRef, type ReactNode, type RefObject } from "react";

export interface ModalProps {
  open: boolean;
  variant?: "dialog" | "alertdialog";
  wide?: boolean;
  busy?: boolean;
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
  title,
  subtitle,
  headerAccessory,
  description,
  initialFocusRef,
  onClose,
  children,
}: ModalProps) {
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const wasOpenRef = useRef(false);

  if (open && !wasOpenRef.current) {
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
  }
  wasOpenRef.current = open;

  const restoreFocus = (): void => {
    const previous = previousFocusRef.current;
    previousFocusRef.current = null;
    if (previous && previous.isConnected) {
      previous.focus();
    }
  };

  useEffect(() => {
    if (!open) {
      restoreFocus();
      return;
    }
    const handleWindowKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape" && !event.defaultPrevented && !busy) {
        onClose();
      }
    };
    window.addEventListener("keydown", handleWindowKeyDown);
    return () => {
      window.removeEventListener("keydown", handleWindowKeyDown);
    };
  }, [open, busy, onClose]);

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
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content
          className={`modal-dialog${wide ? " modal-dialog--wide" : ""}`}
          role={variant}
          tabIndex={-1}
          onOpenAutoFocus={(event) => {
            if (initialFocusRef?.current) {
              event.preventDefault();
              initialFocusRef.current.focus();
            }
          }}
          onCloseAutoFocus={(event) => {
            if (previousFocusRef.current?.isConnected) {
              event.preventDefault();
              restoreFocus();
            }
          }}
          onEscapeKeyDown={(event) => {
            if (busy) {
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
          {headerAccessory || subtitle ? (
            <div className="modal-dialog__header">
              <div>
                <Dialog.Title className="modal-dialog__title">
                  {title}
                </Dialog.Title>
                {subtitle ? (
                  <p className="page-header__subtitle">{subtitle}</p>
                ) : null}
              </div>
              {headerAccessory ?? null}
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
