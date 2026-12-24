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
  const symbol = variant === "error" ? "!" : variant === "empty" ? "○" : "…";
  const isError = variant === "error";

  return (
    <section
      className={`state-panel${isError ? " state-panel--error" : ""}`}
      role={isError ? "alert" : "status"}
      aria-live={isError ? "assertive" : "polite"}
    >
      <span className="badge__symbol" aria-hidden="true">
        {symbol}
      </span>
      <h2 className="state-panel__title">{title}</h2>
      {description ? (
        <p className="state-panel__description">{description}</p>
      ) : null}
      {action ? <div>{action}</div> : null}
    </section>
  );
}
