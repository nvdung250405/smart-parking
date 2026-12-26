import {
  AlertTriangle,
  Check,
  CheckCircle2,
  CircleDot,
  CircleOff,
  Clock,
  HelpCircle,
  Wifi,
  WifiOff,
} from "lucide-react";
import type { ReactNode } from "react";
import type {
  CameraConnectivity,
  SlotStatus,
  ViolationStatus,
  WorkerStatus,
} from "../api/types";

export type BadgeTone = "empty" | "occupied" | "unknown" | "violation" | "info";

export interface StatusBadgeProps {
  tone: BadgeTone;
  icon: ReactNode;
  label: string;
  title?: string | undefined;
  dataStatus?: string | undefined;
}

export function StatusBadge({
  tone,
  icon,
  label,
  title,
  dataStatus,
}: StatusBadgeProps) {
  return (
    <span
      className={`badge badge--${tone}`}
      title={title}
      data-status={dataStatus}
    >
      <span className="badge__symbol" aria-hidden="true">
        {icon}
      </span>
      <span>{label}</span>
    </span>
  );
}

export function SlotStatusBadge({ status }: { status: SlotStatus }) {
  switch (status) {
    case "EMPTY":
      return (
        <StatusBadge
          tone="empty"
          icon={<Check size={14} aria-hidden="true" />}
          label="Trống"
        />
      );
    case "OCCUPIED":
      return (
        <StatusBadge
          tone="occupied"
          icon={<CircleDot size={14} aria-hidden="true" />}
          label="Đã đỗ"
        />
      );
    case "UNKNOWN":
      return (
        <StatusBadge
          tone="unknown"
          icon={<HelpCircle size={14} aria-hidden="true" />}
          label="Không xác định"
        />
      );
  }
}

export function ConnectivityBadge({
  connectivity,
}: {
  connectivity: CameraConnectivity;
}) {
  if (connectivity === "ONLINE") {
    return (
      <StatusBadge
        tone="empty"
        icon={<Wifi size={14} aria-hidden="true" />}
        label="Trực tuyến"
        title="ONLINE"
        dataStatus="ONLINE"
      />
    );
  }
  return (
    <StatusBadge
      tone="occupied"
      icon={<WifiOff size={14} aria-hidden="true" />}
      label="Mất kết nối"
      title="OFFLINE"
      dataStatus="OFFLINE"
    />
  );
}

export function ViolationStatusBadge({ status }: { status: ViolationStatus }) {
  switch (status) {
    case "OPEN":
      return (
        <StatusBadge
          tone="violation"
          icon={<AlertTriangle size={14} aria-hidden="true" />}
          label="Đang mở"
          title="OPEN"
          dataStatus="OPEN"
        />
      );
    case "ACKNOWLEDGED":
      return (
        <StatusBadge
          tone="info"
          icon={<Clock size={14} aria-hidden="true" />}
          label="Đã xác nhận"
          title="ACKNOWLEDGED"
          dataStatus="ACKNOWLEDGED"
        />
      );
    case "RESOLVED":
      return (
        <StatusBadge
          tone="empty"
          icon={<CheckCircle2 size={14} aria-hidden="true" />}
          label="Đã đóng"
          title="RESOLVED"
          dataStatus="RESOLVED"
        />
      );
  }
}

export function WorkerStatusBadge({ status }: { status: WorkerStatus }) {
  switch (status) {
    case "READY":
      return (
        <StatusBadge
          tone="empty"
          icon={<CheckCircle2 size={14} aria-hidden="true" />}
          label="Sẵn sàng"
          title="READY"
          dataStatus="READY"
        />
      );
    case "NO_CAMERAS":
      return (
        <StatusBadge
          tone="unknown"
          icon={<CircleOff size={14} aria-hidden="true" />}
          label="Chưa có camera"
          title="NO_CAMERAS"
          dataStatus="NO_CAMERAS"
        />
      );
    case "DEGRADED":
      return (
        <StatusBadge
          tone="violation"
          icon={<AlertTriangle size={14} aria-hidden="true" />}
          label="Giảm hiệu năng"
          title="DEGRADED"
          dataStatus="DEGRADED"
        />
      );
  }
}
