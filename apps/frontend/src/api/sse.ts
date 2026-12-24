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
  onBatch: (events: readonly QueuedSseEvent[]) => void;
  onConnectionStateChange?: (state: SseConnectionState) => void;
}

const SSE_EVENT_NAMES: readonly SseEventName[] = [
  "slot_states_updated",
  "violation_opened",
  "violation_updated",
  "violation_ended",
  "camera_connectivity_changed",
  "heartbeat",
];

function parseEventData(eventName: SseEventName, raw: string): QueuedSseEvent | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed !== "object" || parsed === null) {
    return null;
  }
  switch (eventName) {
    case "slot_states_updated":
      return {
        event: eventName,
        data: parsed as SseSlotStatesUpdatedData,
      };
    case "violation_opened":
      return {
        event: eventName,
        data: parsed as SseViolationOpenedData,
      };
    case "violation_updated":
      return {
        event: eventName,
        data: parsed as SseViolationUpdatedData,
      };
    case "violation_ended":
      return {
        event: eventName,
        data: parsed as SseViolationEndedData,
      };
    case "camera_connectivity_changed":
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

  options.onConnectionStateChange?.("connecting");
  const source = new EventSource(`/api/v1/events/stream?${search.toString()}`, {
    withCredentials: true,
  });

  let closed = false;
  let queue: QueuedSseEvent[] = [];
  let rafId: number | null = null;
  let fallbackTimer: ReturnType<typeof setTimeout> | null = null;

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
    if (typeof window.requestAnimationFrame === "function") {
      rafId = window.requestAnimationFrame(flush);
    } else {
      fallbackTimer = setTimeout(flush, 16);
    }
  };

  const listeners = SSE_EVENT_NAMES.map((eventName) => {
    const handler = (message: Event): void => {
      if (closed) {
        return;
      }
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
      }
      queue.push(parsed);
      scheduleFlush();
    };
    source.addEventListener(eventName, handler);
    return { eventName, handler };
  });

  const handleOpen = (): void => {
    if (!closed) {
      options.onConnectionStateChange?.("connected");
    }
  };

  const handleError = (): void => {
    if (!closed) {
      options.onConnectionStateChange?.("reconnecting");
    }
  };

  source.addEventListener("open", handleOpen);
  source.addEventListener("error", handleError);

  return () => {
    closed = true;
    queue = [];
    if (rafId !== null && typeof window.cancelAnimationFrame === "function") {
      window.cancelAnimationFrame(rafId);
      rafId = null;
    }
    if (fallbackTimer !== null) {
      clearTimeout(fallbackTimer);
      fallbackTimer = null;
    }
    for (const { eventName, handler } of listeners) {
      source.removeEventListener(eventName, handler);
    }
    source.removeEventListener("open", handleOpen);
    source.removeEventListener("error", handleError);
    source.close();
  };
}
