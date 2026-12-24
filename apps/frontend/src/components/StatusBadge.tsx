import type {
  CameraConnectivity,
  SlotStatus,
  ViolationStatus,
  WorkerStatus,
} from "../api/types";

export type BadgeTone = "empty" | "occupied" | "unknown" | "violation" | "info";

export interface StatusBadgeProps {
  tone: BadgeTone;
  symbol: string;
  label: string;
}

export function StatusBadge({ tone, symbol, label }: StatusBadgeProps) {
  return (
    <span className={`badge badge--${tone}`}>
      <span className="badge__symbol" aria-hidden="true">
        {symbol}
      </span>
      <span>{label}</span>
    </span>
  );
}

export function SlotStatusBadge({ status }: { status: SlotStatus }) {
  switch (status) {
    case "EMPTY":
      return <StatusBadge tone="empty" symbol="✓" label="Trống" />;
    case "OCCUPIED":
      return <StatusBadge tone="occupied" symbol="●" label="Đã đỗ" />;
    case "UNKNOWN":
      return <StatusBadge tone="unknown" symbol="?" label="Không xác định" />;
  }
}

export function ConnectivityBadge({
  connectivity,
}: {
  connectivity: CameraConnectivity;
}) {
  if (connectivity === "ONLINE") {
    return <StatusBadge tone="empty" symbol="●" label="ONLINE" />;
  }
  return <StatusBadge tone="occupied" symbol="×" label="OFFLINE" />;
}

export function ViolationStatusBadge({ status }: { status: ViolationStatus }) {
  switch (status) {
    case "OPEN":
      return <StatusBadge tone="violation" symbol="!" label="Mở" />;
    case "ACKNOWLEDGED":
      return <StatusBadge tone="info" symbol="◐" label="Đã xác nhận" />;
    case "RESOLVED":
      return <StatusBadge tone="empty" symbol="✓" label="Đã đóng" />;
  }
}

export function WorkerStatusBadge({ status }: { status: WorkerStatus }) {
  switch (status) {
    case "READY":
      return <StatusBadge tone="empty" symbol="●" label="READY" />;
    case "NO_CAMERAS":
      return <StatusBadge tone="unknown" symbol="○" label="NO_CAMERAS" />;
    case "DEGRADED":
      return <StatusBadge tone="violation" symbol="!" label="DEGRADED" />;
  }
}
