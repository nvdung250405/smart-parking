import { useCallback, useEffect, useRef, useState } from "react";
import {
  getLotSummary,
  isApiError,
  listCameras,
  listCameraZones,
  listLotSlots,
  listViolations,
  updateViolationStatus,
} from "../../api/client";
import {
  subscribeMonitoringEvents,
  type QueuedSseEvent,
  type SseConnectionState,
} from "../../api/sse";
import {
  DEFAULT_LOT_ID,
  type CameraOccupancySummary,
  type CameraResponse,
  type LotOccupancySummary,
  type SlotStatusDetail,
  type ViolationResponse,
  type ZoneResponse,
} from "../../api/types";

import { isAbortError } from "../../lib/errors";

export interface LiveMonitorState {
  loading: boolean;
  error: string | null;
  actionError: string | null;
  summary: LotOccupancySummary | null;
  cameras: CameraResponse[];
  slots: SlotStatusDetail[];
  noParkingZones: ZoneResponse[];
  openViolations: ViolationResponse[];
  sseState: SseConnectionState;
  acknowledgingIds: ReadonlySet<string>;
  retry: () => void;
  acknowledgeViolation: (violationId: string) => Promise<boolean>;
  applyViolationUpdate: (updated: ViolationResponse) => void;
}

function patchCameraLastFrameAt(
  cameras: CameraResponse[],
  cameraId: string | null,
  timestamp: string,
): { cameras: CameraResponse[]; changed: boolean } {
  if (!cameraId) {
    return { cameras, changed: false };
  }
  let changed = false;
  const next = cameras.map((cam) => {
    if (cam.camera_id !== cameraId) {
      return cam;
    }
    if (cam.last_frame_at !== null && timestamp <= cam.last_frame_at) {
      return cam;
    }
    changed = true;
    return {
      ...cam,
      last_frame_at: timestamp,
    };
  });
  return changed ? { cameras: next, changed: true } : { cameras, changed: false };
}

function recomputeSummary(
  previous: LotOccupancySummary | null,
  cameras: readonly CameraResponse[],
  slots: readonly SlotStatusDetail[],
  updatedAt: string | null,
): LotOccupancySummary {
  const slotsByCamera = new Map<string, SlotStatusDetail[]>();
  for (const slot of slots) {
    const existing = slotsByCamera.get(slot.camera_id);
    if (existing) {
      existing.push(slot);
    } else {
      slotsByCamera.set(slot.camera_id, [slot]);
    }
  }

  let activeCameras = 0;
  let onlineCameras = 0;
  let totalSlots = 0;
  let emptySlots = 0;
  let occupiedSlots = 0;
  let unknownSlots = 0;

  const cameraSummaries: CameraOccupancySummary[] = cameras.map((cam) => {
    if (cam.enabled) {
      activeCameras += 1;
      if (cam.connectivity === "ONLINE") {
        onlineCameras += 1;
      }
    }

    const camSlots = slotsByCamera.get(cam.camera_id) ?? [];
    const forceUnknown = !cam.enabled || cam.connectivity === "OFFLINE";
    let camEmpty = 0;
    let camOccupied = 0;
    let camUnknown = 0;

    for (const slot of camSlots) {
      if (forceUnknown || slot.status === "UNKNOWN") {
        camUnknown += 1;
      } else if (slot.status === "EMPTY") {
        camEmpty += 1;
      } else {
        camOccupied += 1;
      }
    }

    const camTotal = camSlots.length;
    totalSlots += camTotal;
    emptySlots += camEmpty;
    occupiedSlots += camOccupied;
    unknownSlots += camUnknown;

    return {
      camera_id: cam.camera_id,
      lot_id: cam.lot_id,
      camera_name: cam.name,
      enabled: cam.enabled,
      connectivity: cam.connectivity,
      last_frame_at: cam.last_frame_at,
      total_slots: camTotal,
      empty_slots: camEmpty,
      occupied_slots: camOccupied,
      unknown_slots: camUnknown,
      updated_at: updatedAt ?? cam.updated_at,
    };
  });

  return {
    lot_id: previous?.lot_id ?? DEFAULT_LOT_ID,
    lot_name: previous?.lot_name ?? "Bãi đỗ xe",
    active_cameras: activeCameras,
    online_cameras: onlineCameras,
    total_slots: totalSlots,
    empty_slots: emptySlots,
    occupied_slots: occupiedSlots,
    unknown_slots: unknownSlots,
    updated_at: updatedAt ?? previous?.updated_at ?? null,
    cameras: cameraSummaries,
  };
}

export function useLiveMonitor(): LiveMonitorState {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [summary, setSummary] = useState<LotOccupancySummary | null>(null);
  const [cameras, setCameras] = useState<CameraResponse[]>([]);
  const [slots, setSlots] = useState<SlotStatusDetail[]>([]);
  const [noParkingZones, setNoParkingZones] = useState<ZoneResponse[]>([]);
  const [openViolations, setOpenViolations] = useState<ViolationResponse[]>([]);
  const [sseState, setSseState] = useState<SseConnectionState>("connecting");
  const [acknowledgingIds, setAcknowledgingIds] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const [reloadToken, setReloadToken] = useState(0);

  const camerasRef = useRef<CameraResponse[]>([]);
  const slotsRef = useRef<SlotStatusDetail[]>([]);
  const summaryRef = useRef<LotOccupancySummary | null>(null);
  const snapshotAbortRef = useRef<AbortController | null>(null);
  const ackControllersRef = useRef<Map<string, AbortController>>(new Map());
  const prevSseStateRef = useRef<SseConnectionState>("connecting");

  useEffect(() => {
    const controllers = ackControllersRef.current;
    return () => {
      for (const controller of controllers.values()) {
        controller.abort();
      }
      controllers.clear();
    };
  }, []);

  useEffect(() => {
    camerasRef.current = cameras;
  }, [cameras]);

  useEffect(() => {
    slotsRef.current = slots;
  }, [slots]);

  useEffect(() => {
    summaryRef.current = summary;
  }, [summary]);

  const fetchSnapshotData = useCallback(
    async (signal: AbortSignal, silent: boolean): Promise<void> => {
      if (!silent) {
        setLoading(true);
        setError(null);
        setActionError(null);
      }

      try {
        const [summaryRes, slotsRes, camerasRes, violationsRes] =
          await Promise.all([
            getLotSummary(DEFAULT_LOT_ID, signal),
            listLotSlots(DEFAULT_LOT_ID, {}, signal),
            listCameras({ lotId: DEFAULT_LOT_ID }, signal),
            listViolations({ status: "OPEN", limit: 50 }, signal),
          ]);
        if (signal.aborted) {
          return;
        }
        const nextCameras = camerasRes.items;
        const zoneResults = await Promise.allSettled(
          nextCameras.map((cam) =>
            listCameraZones(cam.camera_id, "NO_PARKING", signal),
          ),
        );
        if (signal.aborted) {
          return;
        }
        const nextNoParkingZones: ZoneResponse[] = [];
        for (const result of zoneResults) {
          if (result.status === "fulfilled") {
            nextNoParkingZones.push(...result.value.items);
          }
        }

        const cameraById = new Map(
          nextCameras.map((cam) => [cam.camera_id, cam]),
        );
        const normalizedSlots = slotsRes.items.map((slot) => {
          const cam = cameraById.get(slot.camera_id);
          if (cam && (!cam.enabled || cam.connectivity === "OFFLINE")) {
            return {
              ...slot,
              status: "UNKNOWN" as const,
              confidence: null,
              camera_connectivity: cam.connectivity,
            };
          }
          return slot;
        });

        camerasRef.current = nextCameras;
        slotsRef.current = normalizedSlots;
        summaryRef.current = summaryRes;

        setCameras(nextCameras);
        setSlots(normalizedSlots);
        setNoParkingZones(nextNoParkingZones);
        setSummary(summaryRes);
        setOpenViolations(violationsRes.items);
        setError(null);
        setLoading(false);
      } catch (err: unknown) {
        if (signal.aborted || isAbortError(err)) {
          return;
        }
        if (!silent) {
          setError(
            isApiError(err)
              ? err.message
              : "Không thể tải dữ liệu giám sát. Vui lòng thử lại.",
          );
          setLoading(false);
        }
      }
    },
    [],
  );

  const runSnapshotFetch = useCallback(
    (silent: boolean) => {
      snapshotAbortRef.current?.abort();
      const controller = new AbortController();
      snapshotAbortRef.current = controller;
      void fetchSnapshotData(controller.signal, silent);
    },
    [fetchSnapshotData],
  );

  useEffect(() => {
    runSnapshotFetch(false);
    return () => {
      snapshotAbortRef.current?.abort();
    };
  }, [reloadToken, runSnapshotFetch]);

  const applySseBatch = useCallback((events: readonly QueuedSseEvent[]) => {
    let nextCameras = camerasRef.current;
    let nextSlots = slotsRef.current;
    let camerasChanged = false;
    let slotsChanged = false;
    let latestTimestamp: string | null = null;
    let violationMutations: QueuedSseEvent[] | null = null;

    for (const item of events) {
      switch (item.event) {
        case "camera_connectivity_changed": {
          const { camera_id, new_connectivity, occurred_at } = item.data;
          latestTimestamp = occurred_at;
          nextCameras = nextCameras.map((cam) =>
            cam.camera_id === camera_id
              ? {
                  ...cam,
                  connectivity: new_connectivity,
                  updated_at: occurred_at,
                }
              : cam,
          );
          camerasChanged = true;

          nextSlots = nextSlots.map((slot) => {
            if (slot.camera_id !== camera_id) {
              return slot;
            }
            if (new_connectivity === "OFFLINE") {
              return {
                ...slot,
                status: "UNKNOWN",
                confidence: null,
                camera_connectivity: "OFFLINE",
                updated_at: occurred_at,
              };
            }
            return {
              ...slot,
              camera_connectivity: "ONLINE",
            };
          });
          slotsChanged = true;
          break;
        }
        case "slot_states_updated": {
          const { camera_id, updated_at, slots: updates } = item.data;
          let frameTimestamp = updated_at;
          for (const u of updates) {
            if (u.updated_at > frameTimestamp) {
              frameTimestamp = u.updated_at;
            }
          }
          latestTimestamp = frameTimestamp;

          const patched = patchCameraLastFrameAt(
            nextCameras,
            camera_id,
            frameTimestamp,
          );
          if (patched.changed) {
            nextCameras = patched.cameras;
            camerasChanged = true;
          }

          const cam = nextCameras.find((c) => c.camera_id === camera_id);
          const forceUnknown =
            cam !== undefined && (!cam.enabled || cam.connectivity === "OFFLINE");
          const updateMap = new Map(updates.map((u) => [u.zone_id, u]));

          let anyUpdated = false;
          nextSlots = nextSlots.map((slot) => {
            if (slot.camera_id !== camera_id) {
              return slot;
            }
            const patch = updateMap.get(slot.zone_id);
            if (!patch) {
              return slot;
            }
            anyUpdated = true;
            const nextStatus = forceUnknown ? "UNKNOWN" : patch.status;
            return {
              ...slot,
              status: nextStatus,
              confidence: nextStatus === "UNKNOWN" ? null : patch.confidence,
              updated_at: patch.updated_at,
            };
          });
          if (anyUpdated) {
            slotsChanged = true;
          }
          break;
        }
        case "violation_opened": {
          const { violation } = item.data;
          latestTimestamp = violation.detected_at;
          const patched = patchCameraLastFrameAt(
            nextCameras,
            violation.camera_id,
            violation.detected_at,
          );
          if (patched.changed) {
            nextCameras = patched.cameras;
            camerasChanged = true;
          }
          if (violationMutations === null) {
            violationMutations = [];
          }
          violationMutations.push(item);
          break;
        }
        case "violation_updated": {
          const { camera_id, updated_at } = item.data;
          latestTimestamp = updated_at;
          const patched = patchCameraLastFrameAt(
            nextCameras,
            camera_id,
            updated_at,
          );
          if (patched.changed) {
            nextCameras = patched.cameras;
            camerasChanged = true;
          }
          if (violationMutations === null) {
            violationMutations = [];
          }
          violationMutations.push(item);
          break;
        }
        case "violation_ended": {
          const { camera_id, ended_at, termination_reason } = item.data;
          latestTimestamp = ended_at;
          if (termination_reason !== "CAMERA_OFFLINE") {
            const patched = patchCameraLastFrameAt(
              nextCameras,
              camera_id,
              ended_at,
            );
            if (patched.changed) {
              nextCameras = patched.cameras;
              camerasChanged = true;
            }
          }
          if (violationMutations === null) {
            violationMutations = [];
          }
          violationMutations.push(item);
          break;
        }
        case "heartbeat":
          break;
      }
    }

    if (camerasChanged) {
      camerasRef.current = nextCameras;
      setCameras(nextCameras);
    }

    if (slotsChanged) {
      slotsRef.current = nextSlots;
      setSlots(nextSlots);
    }

    if (camerasChanged || slotsChanged) {
      const nextSummary = recomputeSummary(
        summaryRef.current,
        nextCameras,
        nextSlots,
        latestTimestamp,
      );
      summaryRef.current = nextSummary;
      setSummary(nextSummary);
    }

    if (violationMutations !== null) {
      const mutations = violationMutations;
      setOpenViolations((prev) => {
        let next = [...prev];
        for (const mutation of mutations) {
          if (mutation.event === "violation_opened") {
            const incoming = mutation.data.violation;
            const idx = next.findIndex(
              (v) => v.violation_id === incoming.violation_id,
            );
            if (idx >= 0) {
              next[idx] = incoming;
            } else {
              next = [incoming, ...next];
            }
          } else if (mutation.event === "violation_updated") {
            const { violation_id, duration_sec } = mutation.data;
            next = next.map((v) =>
              v.violation_id === violation_id ? { ...v, duration_sec } : v,
            );
          } else if (mutation.event === "violation_ended") {
            const {
              violation_id,
              ended_at,
              termination_reason,
              duration_sec,
            } = mutation.data;
            next = next.map((v) =>
              v.violation_id === violation_id
                ? {
                    ...v,
                    ended_at,
                    termination_reason,
                    duration_sec,
                  }
                : v,
            );
          }
        }
        return next;
      });
    }
  }, []);

  const handleSseConnectionStateChange = useCallback(
    (nextState: SseConnectionState) => {
      const previous = prevSseStateRef.current;
      prevSseStateRef.current = nextState;
      setSseState(nextState);

      if (previous === "reconnecting" && nextState === "connected") {
        runSnapshotFetch(true);
      }
    },
    [runSnapshotFetch],
  );

  useEffect(() => {
    const unsubscribe = subscribeMonitoringEvents({
      lotId: DEFAULT_LOT_ID,
      onBatch: applySseBatch,
      onConnectionStateChange: handleSseConnectionStateChange,
    });
    return () => {
      unsubscribe();
    };
  }, [applySseBatch, handleSseConnectionStateChange]);

  const retry = useCallback(() => {
    setReloadToken((prev) => prev + 1);
  }, []);

  const acknowledgeViolation = useCallback(
    async (violationId: string): Promise<boolean> => {
      ackControllersRef.current.get(violationId)?.abort();
      const controller = new AbortController();
      ackControllersRef.current.set(violationId, controller);

      setActionError(null);
      setAcknowledgingIds((prev) => {
        const next = new Set(prev);
        next.add(violationId);
        return next;
      });
      try {
        await updateViolationStatus(
          violationId,
          { status: "ACKNOWLEDGED" },
          controller.signal,
        );
        if (controller.signal.aborted) {
          return false;
        }
        setOpenViolations((prev) =>
          prev.filter((v) => v.violation_id !== violationId),
        );
        return true;
      } catch (err: unknown) {
        if (controller.signal.aborted || isAbortError(err)) {
          return false;
        }
        if (isApiError(err) && err.status === 409) {
          setOpenViolations((prev) =>
            prev.filter((v) => v.violation_id !== violationId),
          );
          runSnapshotFetch(true);
        } else {
          setActionError(
            isApiError(err)
              ? err.message
              : "Không thể xác nhận cảnh báo vi phạm. Vui lòng thử lại.",
          );
        }
        return false;
      } finally {
        if (ackControllersRef.current.get(violationId) === controller) {
          ackControllersRef.current.delete(violationId);
        }
        if (!controller.signal.aborted) {
          setAcknowledgingIds((prev) => {
            const next = new Set(prev);
            next.delete(violationId);
            return next;
          });
        }
      }
    },
    [runSnapshotFetch],
  );

  const applyViolationUpdate = useCallback((updated: ViolationResponse) => {
    setOpenViolations((prev) => {
      if (updated.status !== "OPEN") {
        return prev.filter((v) => v.violation_id !== updated.violation_id);
      }
      return prev.map((v) =>
        v.violation_id === updated.violation_id ? updated : v,
      );
    });
  }, []);

  return {
    loading,
    error,
    actionError,
    summary,
    cameras,
    slots,
    noParkingZones,
    openViolations,
    sseState,
    acknowledgingIds,
    retry,
    acknowledgeViolation,
    applyViolationUpdate,
  };
}
