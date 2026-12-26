import {
  DEFAULT_LOT_ID,
  type SseCameraConnectivityChangedData,
  type SseEventName,
  type SseHeartbeatData,
  type SseSlotStatesUpdatedData,
  type SseViolationEndedData,
  type SseViolationOpenedData,
  type SseViolationUpdatedData,
} from "./types";

export type SseConnectionState = "connecting" | "connected" | "reconnecting";

export type QueuedSseEvent =
  | { event: "slot_states_updated"; data: SseSlotStatesUpdatedData }
  | { event: "violation_opened"; data: SseViolationOpenedData }
  | { event: "violation_updated"; data: SseViolationUpdatedData }
  | { event: "violation_ended"; data: SseViolationEndedData }
  | {
      event: "camera_connectivity_changed";
      data: SseCameraConnectivityChangedData;
    }
  | { event: "heartbeat"; data: SseHeartbeatData };

export interface SseSubscriptionOptions {
  lotId?: string;
  cameraId?: string;
  inactivityTimeoutMs?: number;
  onBatch: (events: readonly QueuedSseEvent[]) => void;
  onConnectionStateChange?: (state: SseConnectionState) => void;
}

const DEFAULT_INACTIVITY_TIMEOUT_MS = 45_000;
const MAX_SSE_QUEUE_SIZE = 200;

const SSE_EVENT_NAMES: readonly SseEventName[] = [
  "slot_states_updated",
  "violation_opened",
  "violation_updated",
  "violation_ended",
  "camera_connectivity_changed",
  "heartbeat",
];

export function parseEventData(
  eventName: SseEventName,
  raw: string,
): QueuedSseEvent | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return null;
  }
  const obj = parsed as Record<string, unknown>;
  switch (eventName) {
    case "slot_states_updated":
      if (
        typeof obj.camera_id !== "string" ||
        typeof obj.updated_at !== "string" ||
        !Array.isArray(obj.slots)
      ) {
        return null;
      }
      return {
        event: eventName,
        data: parsed as SseSlotStatesUpdatedData,
      };
    case "violation_opened": {
      const violation = obj.violation;
      if (
        typeof violation !== "object" ||
        violation === null ||
        Array.isArray(violation)
      ) {
        return null;
      }
      const v = violation as Record<string, unknown>;
      if (
        typeof v.violation_id !== "string" ||
        typeof v.camera_id !== "string"
      ) {
        return null;
      }
      return {
        event: eventName,
        data: parsed as SseViolationOpenedData,
      };
    }
    case "violation_updated":
      if (
        typeof obj.violation_id !== "string" ||
        typeof obj.camera_id !== "string" ||
        typeof obj.duration_sec !== "number" ||
        !Number.isFinite(obj.duration_sec) ||
        typeof obj.updated_at !== "string"
      ) {
        return null;
      }
      return {
        event: eventName,
        data: parsed as SseViolationUpdatedData,
      };
    case "violation_ended":
      if (
        typeof obj.violation_id !== "string" ||
        typeof obj.camera_id !== "string" ||
        typeof obj.ended_at !== "string" ||
        typeof obj.duration_sec !== "number" ||
        !Number.isFinite(obj.duration_sec)
      ) {
        return null;
      }
      return {
        event: eventName,
        data: parsed as SseViolationEndedData,
      };
    case "camera_connectivity_changed":
      if (
        typeof obj.camera_id !== "string" ||
        (obj.new_connectivity !== "ONLINE" &&
          obj.new_connectivity !== "OFFLINE") ||
        typeof obj.occurred_at !== "string"
      ) {
        return null;
      }
      return {
        event: eventName,
        data: parsed as SseCameraConnectivityChangedData,
      };
    case "heartbeat":
      return {
        event: eventName,
        data: parsed as SseHeartbeatData,
      };
  }
}

export function subscribeMonitoringEvents(
  options: SseSubscriptionOptions,
): () => void {
  const search = new URLSearchParams();
  search.set("lot_id", options.lotId ?? DEFAULT_LOT_ID);
  if (options.cameraId) {
    search.set("camera_id", options.cameraId);
  }

  const url = `/api/v1/events/stream?${search.toString()}`;
  const inactivityTimeoutMs =
    options.inactivityTimeoutMs ?? DEFAULT_INACTIVITY_TIMEOUT_MS;

  let closed = false;
  let queue: QueuedSseEvent[] = [];
  let rafId: number | null = null;
  let fallbackTimer: ReturnType<typeof setTimeout> | null = null;
  let inactivityTimer: ReturnType<typeof setTimeout> | null = null;
  let activeSource: EventSource | null = null;
  let activeListeners: Array<{
    eventName: SseEventName;
    handler: (message: Event) => void;
  }> = [];

  const clearInactivityTimer = (): void => {
    if (inactivityTimer !== null) {
      clearTimeout(inactivityTimer);
      inactivityTimer = null;
    }
  };

  const flush = (): void => {
    rafId = null;
    fallbackTimer = null;
    if (closed || queue.length === 0) {
      queue = [];
      return;
    }
    const batch = queue;
    queue = [];
    options.onBatch(batch);
  };

  const scheduleFlush = (): void => {
    if (rafId !== null || fallbackTimer !== null) {
      return;
    }
    if (typeof document !== "undefined" && document.hidden) {
      fallbackTimer = setTimeout(flush, 50);
      return;
    }
    if (typeof window.requestAnimationFrame === "function") {
      rafId = window.requestAnimationFrame(flush);
    } else {
      fallbackTimer = setTimeout(flush, 16);
    }
  };

  const handleOpen = (): void => {
    if (closed) {
      return;
    }
    resetInactivityTimer();
    options.onConnectionStateChange?.("connected");
  };

  const handleError = (): void => {
    if (!closed) {
      options.onConnectionStateChange?.("reconnecting");
    }
  };

  const closeActiveSource = (): void => {
    if (activeSource === null) {
      return;
    }
    const source = activeSource;
    activeSource = null;
    for (const { eventName, handler } of activeListeners) {
      source.removeEventListener(eventName, handler);
    }
    activeListeners = [];
    source.removeEventListener("open", handleOpen);
    source.removeEventListener("error", handleError);
    source.close();
  };

  const resetInactivityTimer = (): void => {
    clearInactivityTimer();
    if (closed || inactivityTimeoutMs <= 0) {
      return;
    }
    inactivityTimer = setTimeout(() => {
      inactivityTimer = null;
      if (closed) {
        return;
      }
      closeActiveSource();
      options.onConnectionStateChange?.("reconnecting");
      connect();
    }, inactivityTimeoutMs);
  };

  const connect = (): void => {
    if (closed) {
      return;
    }
    closeActiveSource();
    const source = new EventSource(url, {
      withCredentials: true,
    });
    activeSource = source;

    activeListeners = SSE_EVENT_NAMES.map((eventName) => {
      const handler = (message: Event): void => {
        if (closed || activeSource !== source) {
          return;
        }
        resetInactivityTimer();
        const dataText =
          message instanceof MessageEvent && typeof message.data === "string"
            ? message.data
            : "";
        const parsed = parseEventData(eventName, dataText);
        if (parsed === null) {
          return;
        }
        if (eventName === "heartbeat") {
          options.onConnectionStateChange?.("connected");
          return;
        }
        if (queue.length >= MAX_SSE_QUEUE_SIZE) {
          queue.shift();
        }
        queue.push(parsed);
        scheduleFlush();
      };
      source.addEventListener(eventName, handler);
      return { eventName, handler };
    });

    source.addEventListener("open", handleOpen);
    source.addEventListener("error", handleError);
    resetInactivityTimer();
  };

  options.onConnectionStateChange?.("connecting");
  connect();

  return () => {
    closed = true;
    queue = [];
    clearInactivityTimer();
    if (rafId !== null && typeof window.cancelAnimationFrame === "function") {
      window.cancelAnimationFrame(rafId);
      rafId = null;
    }
    if (fallbackTimer !== null) {
      clearTimeout(fallbackTimer);
      fallbackTimer = null;
    }
    closeActiveSource();
  };
}
