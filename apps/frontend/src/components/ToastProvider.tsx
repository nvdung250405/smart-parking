import { AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

export type ToastTone = "success" | "info" | "warning" | "error";

export interface ToastInput {
  tone: ToastTone;
  message: string;
}

interface ToastItem extends ToastInput {
  id: number;
}

export interface ToastContextValue {
  showToast: (toast: ToastInput) => void;
  dismissToast: (id: number) => void;
  hasProvider: boolean;
}

const MAX_TOASTS = 3;
const AUTO_DISMISS_MS = 4000;

const NOOP_TOAST_CONTEXT: ToastContextValue = {
  showToast: () => {},
  dismissToast: () => {},
  hasProvider: false,
};

const ToastContext = createContext<ToastContextValue>(NOOP_TOAST_CONTEXT);

function renderToastIcon(tone: ToastTone): ReactNode {
  switch (tone) {
    case "success":
      return <CheckCircle2 size={16} aria-hidden="true" />;
    case "info":
      return <Info size={16} aria-hidden="true" />;
    case "warning":
      return <AlertTriangle size={16} aria-hidden="true" />;
    case "error":
      return <AlertTriangle size={16} aria-hidden="true" />;
  }
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const nextIdRef = useRef(1);
  const timersRef = useRef<Map<number, number>>(new Map());

  const clearTimer = useCallback((id: number) => {
    const timerId = timersRef.current.get(id);
    if (timerId !== undefined) {
      window.clearTimeout(timerId);
      timersRef.current.delete(id);
    }
  }, []);

  const dismissToast = useCallback(
    (id: number) => {
      clearTimer(id);
      setToasts((prev) => prev.filter((item) => item.id !== id));
    },
    [clearTimer],
  );

  const showToast = useCallback(
    (toast: ToastInput) => {
      const id = nextIdRef.current;
      nextIdRef.current += 1;

      setToasts((prev) => {
        const next = [...prev, { id, ...toast }];
        if (next.length > MAX_TOASTS) {
          const evicted = next.slice(0, next.length - MAX_TOASTS);
          for (const item of evicted) {
            clearTimer(item.id);
          }
          return next.slice(next.length - MAX_TOASTS);
        }
        return next;
      });

      const timerId = window.setTimeout(() => {
        timersRef.current.delete(id);
        setToasts((prev) => prev.filter((item) => item.id !== id));
      }, AUTO_DISMISS_MS);
      timersRef.current.set(id, timerId);
    },
    [clearTimer],
  );

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      for (const timerId of timers.values()) {
        window.clearTimeout(timerId);
      }
      timers.clear();
    };
  }, []);

  const value = useMemo<ToastContextValue>(
    () => ({
      showToast,
      dismissToast,
      hasProvider: true,
    }),
    [showToast, dismissToast],
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <section className="toast-region" aria-label="Thông báo hệ thống">
        {toasts.map((toast) => {
          const isError = toast.tone === "error";
          return (
            <div
              key={toast.id}
              className={`toast-item toast-item--${toast.tone}`}
              role={isError ? "alert" : "status"}
              aria-live={isError ? "assertive" : "polite"}
            >
              <span className="toast-item__icon" aria-hidden="true">
                {renderToastIcon(toast.tone)}
              </span>
              <span className="toast-item__message">{toast.message}</span>
              <button
                type="button"
                className="toast-item__close"
                aria-label="Đóng thông báo"
                onClick={() => {
                  dismissToast(toast.id);
                }}
              >
                <X size={14} aria-hidden="true" />
              </button>
            </div>
          );
        })}
      </section>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  return useContext(ToastContext);
}
