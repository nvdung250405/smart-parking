import { AlertTriangle, Inbox, Loader2 } from "lucide-react";
import type { ReactNode } from "react";

export interface StatePanelProps {
  variant: "loading" | "empty" | "error";
  title: string;
  description?: string;
  action?: ReactNode;
}

export function StatePanel({
  variant,
  title,
  description,
  action,
}: StatePanelProps) {
  const isError = variant === "error";
  const icon =
    variant === "error" ? (
      <AlertTriangle size={24} aria-hidden="true" />
    ) : variant === "empty" ? (
      <Inbox size={24} aria-hidden="true" />
    ) : (
      <Loader2 size={24} className="icon-spin" aria-hidden="true" />
    );

  return (
    <section
      className={`state-panel${isError ? " state-panel--error" : ""}`}
      role={isError ? "alert" : "status"}
      aria-live={isError ? "assertive" : "polite"}
    >
      <span className="state-panel__icon" aria-hidden="true">
        {icon}
      </span>
      <h2 className="state-panel__title">{title}</h2>
      {description ? (
        <p className="state-panel__description">{description}</p>
      ) : null}
      {action ? <div>{action}</div> : null}
    </section>
  );
}
