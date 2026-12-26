import {
  DEFAULT_LOT_ID,
  type CameraCreateRequest,
  type CameraListResponse,
  type CameraLogEventType,
  type CameraResponse,
  type CameraSlotsResponse,
  type CameraStatusLogListResponse,
  type CameraUpdateRequest,
  type ErrorDetail,
  type ErrorResponse,
  type LotOccupancySummary,
  type LotSlotsResponse,
  type SlotStatus,
  type SystemHealthResponse,
  type SystemSettingsResponse,
  type SystemSettingsUpdateRequest,
  type ViolationListResponse,
  type ViolationResponse,
  type ViolationStatus,
  type ViolationStatusUpdateRequest,
  type ZoneCreateRequest,
  type ZoneListResponse,
  type ZoneResponse,
  type ZoneType,
  type ZoneUpdateRequest,
} from "./types";

export class ApiError extends Error {
  public readonly status: number;
  public readonly errorCode: string;
  public readonly details: readonly ErrorDetail[];
  public readonly requestId: string | null;

  constructor(
    status: number,
    errorCode: string,
    message: string,
    details: readonly ErrorDetail[] = [],
    requestId: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.errorCode = errorCode;
    this.details = details;
    this.requestId = requestId;
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

function isErrorResponsePayload(value: unknown): value is ErrorResponse {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const obj = value as Record<string, unknown>;
  return (
    typeof obj.error_code === "string" &&
    typeof obj.message === "string" &&
    Array.isArray(obj.details) &&
    typeof obj.request_id === "string"
  );
}

async function parseApiError(response: Response): Promise<ApiError> {
  const headerRequestId = response.headers.get("X-Request-Id");
  try {
    const body: unknown = await response.json();
    if (isErrorResponsePayload(body)) {
      return new ApiError(
        response.status,
        body.error_code,
        body.message,
        body.details,
        body.request_id,
      );
    }
  } catch {
    // Fallback below when response body is not JSON.
  }
  return new ApiError(
    response.status,
    "HTTP_ERROR",
    `Yêu cầu thất bại (HTTP ${response.status}).`,
    [],
    headerRequestId,
  );
}

function buildQuery(
  params: Record<string, string | number | boolean | null | undefined>,
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const DEFAULT_REQUEST_TIMEOUT_MS = 15_000;

async function fetchWithTimeout(
  input: RequestInfo | URL,
  init: RequestInit = {},
  timeoutMs: number = DEFAULT_REQUEST_TIMEOUT_MS,
): Promise<Response> {
  const callerSignal = init.signal ?? undefined;
  const controller = new AbortController();
  let timedOut = false;

  const onCallerAbort = (): void => {
    controller.abort();
  };

  if (callerSignal) {
    if (callerSignal.aborted) {
      controller.abort();
    } else {
      callerSignal.addEventListener("abort", onCallerAbort, { once: true });
    }
  }

  let timerId: ReturnType<typeof setTimeout> | null = null;
  const timeoutPromise =
    timeoutMs > 0
      ? new Promise<never>((_, reject) => {
          timerId = setTimeout(() => {
            timedOut = true;
            controller.abort();
            reject(
              new ApiError(
                408,
                "REQUEST_TIMEOUT",
                "Yêu cầu quá thời gian chờ. Vui lòng thử lại.",
              ),
            );
          }, timeoutMs);
        })
      : null;

  try {
    const fetchPromise = fetch(input, {
      ...init,
      signal: controller.signal,
    });
    if (timeoutPromise) {
      void fetchPromise.catch(() => {});
      return await Promise.race([fetchPromise, timeoutPromise]);
    }
    return await fetchPromise;
  } catch (error: unknown) {
    if (timedOut && !callerSignal?.aborted) {
      throw new ApiError(
        408,
        "REQUEST_TIMEOUT",
        "Yêu cầu quá thời gian chờ. Vui lòng thử lại.",
      );
    }
    throw error;
  } finally {
    if (timerId !== null) {
      clearTimeout(timerId);
    }
    if (callerSignal) {
      callerSignal.removeEventListener("abort", onCallerAbort);
    }
  }
}

async function requestJson<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PATCH" | "DELETE";
    body?: unknown;
    signal?: AbortSignal | undefined;
  } = {},
): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  const init: RequestInit = {
    method: options.method ?? "GET",
    credentials: "same-origin",
    headers,
  };
  if (options.signal !== undefined) {
    init.signal = options.signal;
  }
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  const response = await fetchWithTimeout(path, init);
  if (!response.ok) {
    throw await parseApiError(response);
  }
  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiError(
      response.status,
      "INVALID_RESPONSE",
      "Phản hồi từ máy chủ không đúng định dạng JSON.",
      [],
      null,
    );
  }
}

async function requestVoid(
  path: string,
  options: {
    method: "DELETE";
    signal?: AbortSignal | undefined;
  },
): Promise<void> {
  const init: RequestInit = {
    method: options.method,
    credentials: "same-origin",
  };
  if (options.signal !== undefined) {
    init.signal = options.signal;
  }
  const response = await fetchWithTimeout(path, init);
  if (!response.ok) {
    throw await parseApiError(response);
  }
}

export function getLotSummary(
  lotId: string = DEFAULT_LOT_ID,
  signal?: AbortSignal,
): Promise<LotOccupancySummary> {
  return requestJson<LotOccupancySummary>(
    `/api/v1/lots/${encodeURIComponent(lotId)}/summary`,
    { signal },
  );
}

export function listLotSlots(
  lotId: string = DEFAULT_LOT_ID,
  params: { cameraId?: string; status?: SlotStatus } = {},
  signal?: AbortSignal,
): Promise<LotSlotsResponse> {
  const query = buildQuery({
    camera_id: params.cameraId,
    status: params.status,
  });
  return requestJson<LotSlotsResponse>(
    `/api/v1/lots/${encodeURIComponent(lotId)}/slots${query}`,
    { signal },
  );
}

export function listCameraSlots(
  cameraId: string,
  signal?: AbortSignal,
): Promise<CameraSlotsResponse> {
  return requestJson<CameraSlotsResponse>(
    `/api/v1/cameras/${encodeURIComponent(cameraId)}/slots`,
    { signal },
  );
}

export function listCameras(
  params: { lotId?: string; enabled?: boolean } = {},
  signal?: AbortSignal,
): Promise<CameraListResponse> {
  const query = buildQuery({
    lot_id: params.lotId ?? DEFAULT_LOT_ID,
    enabled: params.enabled,
  });
  return requestJson<CameraListResponse>(`/api/v1/cameras${query}`, { signal });
}

export function createCamera(
  payload: CameraCreateRequest,
  signal?: AbortSignal,
): Promise<CameraResponse> {
  return requestJson<CameraResponse>("/api/v1/cameras", {
    method: "POST",
    body: payload,
    signal,
  });
}

export function updateCamera(
  cameraId: string,
  payload: CameraUpdateRequest,
  signal?: AbortSignal,
): Promise<CameraResponse> {
  return requestJson<CameraResponse>(
    `/api/v1/cameras/${encodeURIComponent(cameraId)}`,
    {
      method: "PATCH",
      body: payload,
      signal,
    },
  );
}

export function deleteCamera(
  cameraId: string,
  signal?: AbortSignal,
): Promise<void> {
  return requestVoid(`/api/v1/cameras/${encodeURIComponent(cameraId)}`, {
    method: "DELETE",
    signal,
  });
}

export function listCameraZones(
  cameraId: string,
  zoneType?: ZoneType,
  signal?: AbortSignal,
): Promise<ZoneListResponse> {
  const query = buildQuery({ zone_type: zoneType });
  return requestJson<ZoneListResponse>(
    `/api/v1/cameras/${encodeURIComponent(cameraId)}/zones${query}`,
    { signal },
  );
}

export function createCameraZone(
  cameraId: string,
  payload: ZoneCreateRequest,
  signal?: AbortSignal,
): Promise<ZoneResponse> {
  return requestJson<ZoneResponse>(
    `/api/v1/cameras/${encodeURIComponent(cameraId)}/zones`,
    {
      method: "POST",
      body: payload,
      signal,
    },
  );
}

export function updateZone(
  zoneId: string,
  payload: ZoneUpdateRequest,
  signal?: AbortSignal,
): Promise<ZoneResponse> {
  return requestJson<ZoneResponse>(
    `/api/v1/zones/${encodeURIComponent(zoneId)}`,
    {
      method: "PATCH",
      body: payload,
      signal,
    },
  );
}

export function deleteZone(
  zoneId: string,
  signal?: AbortSignal,
): Promise<void> {
  return requestVoid(`/api/v1/zones/${encodeURIComponent(zoneId)}`, {
    method: "DELETE",
    signal,
  });
}

export function listViolations(
  params: {
    cameraId?: string;
    status?: ViolationStatus;
    from?: string;
    to?: string;
    limit?: number;
    cursor?: string;
  } = {},
  signal?: AbortSignal,
): Promise<ViolationListResponse> {
  const query = buildQuery({
    camera_id: params.cameraId,
    status: params.status,
    from: params.from,
    to: params.to,
    limit: params.limit,
    cursor: params.cursor,
  });
  return requestJson<ViolationListResponse>(`/api/v1/violations${query}`, {
    signal,
  });
}

export function getViolation(
  violationId: string,
  signal?: AbortSignal,
): Promise<ViolationResponse> {
  return requestJson<ViolationResponse>(
    `/api/v1/violations/${encodeURIComponent(violationId)}`,
    { signal },
  );
}

export function updateViolationStatus(
  violationId: string,
  payload: ViolationStatusUpdateRequest,
  signal?: AbortSignal,
): Promise<ViolationResponse> {
  return requestJson<ViolationResponse>(
    `/api/v1/violations/${encodeURIComponent(violationId)}`,
    {
      method: "PATCH",
      body: payload,
      signal,
    },
  );
}

export function getSystemHealth(
  signal?: AbortSignal,
): Promise<SystemHealthResponse> {
  return requestJson<SystemHealthResponse>("/api/v1/system/health", {
    signal,
  });
}

export function listSystemLogs(
  params: {
    cameraId?: string;
    eventType?: CameraLogEventType;
    limit?: number;
    cursor?: string;
  } = {},
  signal?: AbortSignal,
): Promise<CameraStatusLogListResponse> {
  const query = buildQuery({
    camera_id: params.cameraId,
    event_type: params.eventType,
    limit: params.limit,
    cursor: params.cursor,
  });
  return requestJson<CameraStatusLogListResponse>(
    `/api/v1/system/logs${query}`,
    { signal },
  );
}

export function getSystemSettings(
  signal?: AbortSignal,
): Promise<SystemSettingsResponse> {
  return requestJson<SystemSettingsResponse>("/api/v1/system/settings", {
    signal,
  });
}

export function updateSystemSettings(
  payload: SystemSettingsUpdateRequest,
  signal?: AbortSignal,
): Promise<SystemSettingsResponse> {
  return requestJson<SystemSettingsResponse>("/api/v1/system/settings", {
    method: "PATCH",
    body: payload,
    signal,
  });
}

export async function fetchProtectedImageBlob(
  url: string,
  signal?: AbortSignal,
): Promise<Blob> {
  if (
    !url.startsWith("/api/v1/") ||
    url.startsWith("//") ||
    url.includes("\\")
  ) {
    throw new ApiError(
      400,
      "INVALID_IMAGE_URL",
      "Đường dẫn ảnh không hợp lệ.",
    );
  }
  const init: RequestInit = {
    method: "GET",
    credentials: "same-origin",
    headers: { Accept: "image/jpeg" },
  };
  if (signal !== undefined) {
    init.signal = signal;
  }
  const response = await fetchWithTimeout(url, init);
  if (!response.ok) {
    throw await parseApiError(response);
  }
  const contentType = response.headers.get("content-type");
  if (contentType && !contentType.toLowerCase().startsWith("image/")) {
    throw new ApiError(
      response.status,
      "INVALID_IMAGE_RESPONSE",
      "Phản hồi từ máy chủ không phải định dạng ảnh hợp lệ.",
      [],
      response.headers.get("X-Request-Id"),
    );
  }
  const blob = await response.blob();
  if (blob.size <= 0) {
    throw new ApiError(
      response.status,
      "EMPTY_IMAGE_RESPONSE",
      "Ảnh nhận được từ máy chủ bị rỗng.",
      [],
      response.headers.get("X-Request-Id"),
    );
  }
  return blob;
}

export function getCameraStreamUrl(cameraId: string): string {
  return `/api/v1/cameras/${encodeURIComponent(cameraId)}/stream`;
}

export function getCameraSnapshotUrl(cameraId: string): string {
  return `/api/v1/cameras/${encodeURIComponent(cameraId)}/snapshot`;
}

export function mapFieldErrors(error: ApiError): Record<string, string> {
  const map: Record<string, string> = {};
  for (const detail of error.details) {
    if (detail.field) {
      map[detail.field] = detail.reason;
    }
  }
  return map;
}
