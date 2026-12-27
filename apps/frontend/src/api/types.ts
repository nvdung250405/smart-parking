export type NormalizedPoint = readonly [number, number];
export type NormalizedPolygon = readonly NormalizedPoint[];

export type SourceType = "RTSP" | "VIDEO_FILE";
export type CameraConnectivity = "ONLINE" | "OFFLINE";
export type ZoneType = "PARKING_SLOT" | "NO_PARKING";
export type SlotStatus = "EMPTY" | "OCCUPIED" | "UNKNOWN";
export type ViolationStatus = "OPEN" | "ACKNOWLEDGED" | "RESOLVED";
export type ViolationStatusUpdate = "ACKNOWLEDGED" | "RESOLVED";
export type TerminationReason = "VEHICLE_LEFT" | "CAMERA_OFFLINE";
export type SnapshotStorageStatus = "ACTIVE" | "DELETED_TTL" | "DELETED_QUOTA";
export type WorkerStatus = "READY" | "NO_CAMERAS" | "DEGRADED";
export type ExecutionProviderOrNone = "CUDA" | "OPENVINO" | "CPU" | "NONE";
export type CameraLogEventType =
  | "CONNECTIVITY_CHANGE"
  | "STREAM_ERROR"
  | "WORKER_RESTART"
  | "EOF_LOOP_RESET";

export interface ErrorDetail {
  field: string | null;
  reason: string;
}

export interface ErrorResponse {
  error_code: string;
  message: string;
  details: ErrorDetail[];
  request_id: string;
}

export interface CursorPaginationMeta {
  limit: number;
  next_cursor: string | null;
  has_more: boolean;
}

export interface CameraCreateRequest {
  lot_id?: string;
  name: string;
  source_type: SourceType;
  source_uri: string;
  loop_enabled?: boolean;
  enabled?: boolean;
}

export interface CameraUpdateRequest {
  name?: string;
  source_type?: SourceType;
  source_uri?: string;
  loop_enabled?: boolean;
  enabled?: boolean;
}

export interface CameraResponse {
  camera_id: string;
  lot_id: string;
  name: string;
  source_type: SourceType;
  source_uri_masked: string;
  loop_enabled: boolean;
  enabled: boolean;
  connectivity: CameraConnectivity;
  last_frame_at: string | null;
  last_heartbeat_at: string | null;
  last_error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface CameraListResponse {
  items: CameraResponse[];
}

export interface ZoneCreateRequest {
  label: string;
  zone_type: ZoneType;
  polygon: NormalizedPolygon;
  violation_threshold_sec: number | null;
}

export interface ZoneUpdateRequest {
  label?: string;
  polygon?: NormalizedPolygon;
  violation_threshold_sec?: number | null;
}

export interface ZoneResponse {
  zone_id: string;
  camera_id: string;
  label: string;
  zone_type: ZoneType;
  polygon: NormalizedPolygon;
  violation_threshold_sec: number | null;
  created_at: string;
  updated_at: string;
}

export interface ZoneListResponse {
  items: ZoneResponse[];
}

export interface CameraOccupancySummary {
  camera_id: string;
  lot_id: string;
  camera_name: string;
  enabled: boolean;
  connectivity: CameraConnectivity;
  last_frame_at: string | null;
  total_slots: number;
  empty_slots: number;
  occupied_slots: number;
  unknown_slots: number;
  updated_at: string | null;
}

export interface LotOccupancySummary {
  lot_id: string;
  lot_name: string;
  active_cameras: number;
  online_cameras: number;
  total_slots: number;
  empty_slots: number;
  occupied_slots: number;
  unknown_slots: number;
  updated_at: string | null;
  cameras: CameraOccupancySummary[];
}

export interface SlotStatusDetail {
  zone_id: string;
  camera_id: string;
  label: string;
  polygon: NormalizedPolygon;
  status: SlotStatus;
  confidence: number | null;
  camera_connectivity: CameraConnectivity;
  updated_at: string | null;
}

export interface LotSlotsResponse {
  lot_id: string;
  updated_at: string | null;
  items: SlotStatusDetail[];
}

export interface CameraSlotsResponse {
  camera_id: string;
  lot_id: string;
  camera_name: string;
  connectivity: CameraConnectivity;
  last_frame_at: string | null;
  updated_at: string | null;
  summary: CameraOccupancySummary;
  items: SlotStatusDetail[];
}

export interface SnapshotMeta {
  snapshot_id: string;
  captured_at: string;
  anonymized: true;
  expires_at: string;
  storage_status: SnapshotStorageStatus;
  image_url: string | null;
  deleted_at: string | null;
}

export interface ViolationResponse {
  violation_id: string;
  camera_id: string | null;
  zone_id: string | null;
  camera_name_snapshot: string;
  zone_label_snapshot: string;
  started_at: string;
  detected_at: string;
  ended_at: string | null;
  termination_reason: TerminationReason | null;
  duration_sec: number;
  status: ViolationStatus;
  acknowledged_at: string | null;
  resolved_at: string | null;
  snapshot: SnapshotMeta | null;
}

export interface ViolationListResponse {
  items: ViolationResponse[];
  pagination: CursorPaginationMeta;
}

export interface ViolationStatusUpdateRequest {
  status: ViolationStatusUpdate;
}

export interface CameraHealthItem {
  camera_id: string;
  name: string;
  enabled: boolean;
  connectivity: CameraConnectivity;
  fps: number;
  inference_ms: number;
  last_frame_at: string | null;
  last_heartbeat_at: string | null;
  last_error_message: string | null;
}

export interface SystemHealthResponse {
  worker_status: WorkerStatus;
  worker_pid: number | null;
  worker_rss_mb: number | null;
  execution_provider: ExecutionProviderOrNone;
  snapshot_storage_used_mb: number;
  snapshot_quota_mb: number;
  config_version: number;
  server_time: string;
  cameras: CameraHealthItem[];
}

export interface CameraStatusLogItem {
  log_id: number;
  camera_id: string | null;
  event_type: CameraLogEventType;
  previous_connectivity: CameraConnectivity | null;
  new_connectivity: CameraConnectivity | null;
  message: string;
  occurred_at: string;
}

export interface CameraStatusLogListResponse {
  items: CameraStatusLogItem[];
  pagination: CursorPaginationMeta;
}

export interface SystemSettingsResponse {
  ttl_days: number;
  debounce_occupied_sec: number;
  debounce_empty_sec: number;
  grace_period_sec: number;
  default_violation_threshold_sec: number;
  camera_offline_timeout_sec: number;
  bottom_band_ratio: number;
  snapshot_quota_mb: number;
  worker_max_fps: number | null;
  config_version: number;
  lan_readonly_enabled: boolean;
  updated_at: string;
}

export interface SystemSettingsUpdateRequest {
  ttl_days?: number;
  debounce_occupied_sec?: number;
  debounce_empty_sec?: number;
  grace_period_sec?: number;
  default_violation_threshold_sec?: number;
  camera_offline_timeout_sec?: number;
  bottom_band_ratio?: number;
  snapshot_quota_mb?: number;
  worker_max_fps?: number | null;
  lan_readonly_enabled?: boolean;
}

export interface SseSlotStateItem {
  zone_id: string;
  status: SlotStatus;
  confidence: number | null;
  updated_at: string;
}

export interface SseSlotStatesUpdatedData {
  camera_id: string;
  updated_at: string;
  slots: SseSlotStateItem[];
}

export interface SseViolationOpenedData {
  violation: ViolationResponse;
}

export interface SseViolationUpdatedData {
  violation_id: string;
  camera_id: string | null;
  zone_id: string | null;
  duration_sec: number;
  updated_at: string;
}

export interface SseViolationEndedData {
  violation_id: string;
  camera_id: string | null;
  zone_id: string | null;
  ended_at: string;
  termination_reason: TerminationReason;
  duration_sec: number;
}

export interface SseCameraConnectivityChangedData {
  camera_id: string;
  previous_connectivity: CameraConnectivity | null;
  new_connectivity: CameraConnectivity;
  occurred_at: string;
}

export interface SseHeartbeatData {
  server_time: string;
}

export type SseEventName =
  | "slot_states_updated"
  | "violation_opened"
  | "violation_updated"
  | "violation_ended"
  | "camera_connectivity_changed"
  | "heartbeat";

export const DEFAULT_LOT_ID = "default-lot";
