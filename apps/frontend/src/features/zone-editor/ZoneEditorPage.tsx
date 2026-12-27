import { AlertTriangle, Check, CheckCircle2, Pause, Plus } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  createCameraZone,
  deleteZone,
  fetchProtectedImageBlob,
  getCameraSnapshotUrl,
  isApiError,
  listCameras,
  listCameraZones,
  mapFieldErrors,
  updateZone,
} from "../../api/client";
import {
  DEFAULT_LOT_ID,
  type CameraResponse,
  type NormalizedPoint,
  type ZoneCreateRequest,
  type ZoneResponse,
  type ZoneType,
  type ZoneUpdateRequest,
} from "../../api/types";
import type { AppNavigateTarget } from "../../components/AppShell";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { StatePanel } from "../../components/StatePanel";
import { ConnectivityBadge, StatusBadge } from "../../components/StatusBadge";
import { useToast } from "../../components/ToastProvider";
import {
  arePolygonsEqual,
  usePolygonHistory,
} from "../../hooks/usePolygonHistory";
import { isAbortError } from "../../lib/errors";
import {
  duplicatePolygonOffset,
  findOverlappingSlotLabels,
  insetPolygon,
  roundNormalized,
  translatePolygonClamped,
} from "../../lib/geometry";
import { ZoneCanvas, type ZoneEditorMode } from "./ZoneCanvas";
import { ZoneForm } from "./ZoneForm";
import "./zone-editor.css";

export interface ZoneEditorPageProps {
  initialCameraId?: string | null | undefined;
  onCameraChange?: ((cameraId: string | null) => void) | undefined;
  onNavigate: (target: AppNavigateTarget) => void;
  onDirtyChange?: ((dirty: boolean) => void) | undefined;
}

type PendingDiscardAction =
  | { type: "select_zone"; zone: ZoneResponse }
  | { type: "new_zone" }
  | { type: "select_camera"; cameraId: string | null };

const DUPLICATE_SUFFIX = " (bản sao)";
const MAX_ZONE_LABEL_LENGTH = 64;

function buildDuplicateLabel(base: string): string {
  const trimmed = base.trim();
  if (trimmed.length + DUPLICATE_SUFFIX.length <= MAX_ZONE_LABEL_LENGTH) {
    return `${trimmed}${DUPLICATE_SUFFIX}`;
  }
  const sliceLen = Math.max(1, MAX_ZONE_LABEL_LENGTH - DUPLICATE_SUFFIX.length);
  return `${trimmed.slice(0, sliceLen)}${DUPLICATE_SUFFIX}`;
}

export function ZoneEditorPage({
  initialCameraId = null,
  onCameraChange,
  onNavigate,
  onDirtyChange,
}: ZoneEditorPageProps) {
  const { showToast, hasProvider: hasToastProvider } = useToast();
  const [loadingCameras, setLoadingCameras] = useState(true);
  const [cameraError, setCameraError] = useState<string | null>(null);
  const [cameras, setCameras] = useState<CameraResponse[]>([]);
  const [selectedCameraId, setSelectedCameraId] = useState<string | null>(null);
  const [cameraReloadToken, setCameraReloadToken] = useState(0);

  const [zones, setZones] = useState<ZoneResponse[]>([]);
  const [loadingZones, setLoadingZones] = useState(false);
  const [zonesError, setZonesError] = useState<string | null>(null);

  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [snapshotLoading, setSnapshotLoading] = useState(false);
  const [snapshotError, setSnapshotError] = useState<string | null>(null);
  const [snapshotOffline, setSnapshotOffline] = useState(false);
  const [snapshotReloadToken, setSnapshotReloadToken] = useState(0);

  const [mode, setMode] = useState<ZoneEditorMode>("draw");
  const [selectedZoneId, setSelectedZoneId] = useState<string | null>(null);
  const [label, setLabel] = useState("");
  const [zoneType, setZoneType] = useState<ZoneType>("PARKING_SLOT");
  const [thresholdSec, setThresholdSec] = useState("60");
  const polygonHistory = usePolygonHistory([], 20);
  const polygon = polygonHistory.present;
  const {
    push: pushPolygon,
    replaceWithoutHistory: replacePolygonPreview,
    commitSnapshot: commitPolygonSnapshot,
    undo: undoPolygonHistory,
    redo: redoPolygonHistory,
    reset: resetPolygonHistory,
  } = polygonHistory;
  const [draftClosed, setDraftClosed] = useState(false);

  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [zoneListFilter, setZoneListFilter] = useState<"ALL" | ZoneType>("ALL");
  const [pendingAction, setPendingAction] =
    useState<PendingDiscardAction | null>(null);

  const activeBlobUrlRef = useRef<string | null>(null);
  const mutationAbortRef = useRef<AbortController | null>(null);
  const selectedCameraIdRef = useRef<string | null>(selectedCameraId);
  const initialCameraIdRef = useRef<string | null>(initialCameraId);
  const appliedInitialCameraRef = useRef<string | null>(null);

  useEffect(() => {
    selectedCameraIdRef.current = selectedCameraId;
  }, [selectedCameraId]);

  useEffect(() => {
    initialCameraIdRef.current = initialCameraId;
  }, [initialCameraId]);

  const revokeBlobUrl = useCallback(() => {
    if (activeBlobUrlRef.current) {
      URL.revokeObjectURL(activeBlobUrlRef.current);
      activeBlobUrlRef.current = null;
    }
    setBlobUrl(null);
  }, []);

  useEffect(() => {
    return () => {
      if (activeBlobUrlRef.current) {
        URL.revokeObjectURL(activeBlobUrlRef.current);
        activeBlobUrlRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    setSaving(false);
    setDeleting(false);
    setZoneListFilter("ALL");
    return () => {
      mutationAbortRef.current?.abort();
      mutationAbortRef.current = null;
    };
  }, [selectedCameraId]);

  const resetForm = useCallback(() => {
    setMode("draw");
    setSelectedZoneId(null);
    setLabel("");
    setZoneType("PARKING_SLOT");
    setThresholdSec("60");
    resetPolygonHistory([]);
    setDraftClosed(false);
    setSubmitError(null);
    setFieldErrors({});
  }, [resetPolygonHistory]);

  useEffect(() => {
    const controller = new AbortController();
    setLoadingCameras(true);
    setCameraError(null);

    listCameras({ lotId: DEFAULT_LOT_ID }, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) {
          return;
        }
        setCameras(res.items);
        setSelectedCameraId((prev) => {
          const preferredId = initialCameraIdRef.current;
          if (
            preferredId &&
            appliedInitialCameraRef.current !== preferredId &&
            res.items.some((c) => c.camera_id === preferredId)
          ) {
            appliedInitialCameraRef.current = preferredId;
            return preferredId;
          }
          if (prev && res.items.some((c) => c.camera_id === prev)) {
            return prev;
          }
          return res.items[0]?.camera_id ?? null;
        });
        setLoadingCameras(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || isAbortError(err)) {
          return;
        }
        setCameraError(
          isApiError(err)
            ? err.message
            : "Không thể tải danh sách camera.",
        );
        setLoadingCameras(false);
      });

    return () => {
      controller.abort();
    };
  }, [cameraReloadToken]);

  useEffect(() => {
    if (
      initialCameraId &&
      appliedInitialCameraRef.current !== initialCameraId &&
      cameras.some((c) => c.camera_id === initialCameraId)
    ) {
      appliedInitialCameraRef.current = initialCameraId;
      setSelectedCameraId(initialCameraId);
    }
  }, [initialCameraId, cameras]);

  useEffect(() => {
    if (!selectedCameraId) {
      setZones([]);
      return;
    }

    const controller = new AbortController();
    setLoadingZones(true);
    setZonesError(null);
    resetForm();

    listCameraZones(selectedCameraId, undefined, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) {
          return;
        }
        setZones(res.items);
        setLoadingZones(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || isAbortError(err)) {
          return;
        }
        setZonesError(
          isApiError(err) ? err.message : "Không thể tải danh sách vùng.",
        );
        setLoadingZones(false);
      });

    return () => {
      controller.abort();
    };
  }, [selectedCameraId, resetForm]);

  useEffect(() => {
    if (!selectedCameraId) {
      revokeBlobUrl();
      setSnapshotError(null);
      setSnapshotOffline(false);
      return;
    }

    const controller = new AbortController();
    setSnapshotLoading(true);
    setSnapshotError(null);
    setSnapshotOffline(false);

    fetchProtectedImageBlob(
      getCameraSnapshotUrl(selectedCameraId),
      controller.signal,
    )
      .then((blob) => {
        if (controller.signal.aborted) {
          return;
        }
        const nextUrl = URL.createObjectURL(blob);
        if (activeBlobUrlRef.current) {
          URL.revokeObjectURL(activeBlobUrlRef.current);
        }
        activeBlobUrlRef.current = nextUrl;
        setBlobUrl(nextUrl);
        setSnapshotOffline(false);
        setSnapshotError(null);
        setSnapshotLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || isAbortError(err)) {
          return;
        }
        revokeBlobUrl();
        if (
          isApiError(err) &&
          (err.status === 503 || err.errorCode === "CAMERA_OFFLINE_NO_FRAME")
        ) {
          setSnapshotOffline(true);
          setSnapshotError(err.message);
        } else {
          setSnapshotOffline(false);
          setSnapshotError(
            isApiError(err)
              ? err.message
              : "Không thể tải ảnh tham chiếu từ camera.",
          );
        }
        setSnapshotLoading(false);
      });

    return () => {
      controller.abort();
    };
  }, [selectedCameraId, snapshotReloadToken, revokeBlobUrl]);

  const selectedCamera =
    cameras.find((cam) => cam.camera_id === selectedCameraId) ?? null;
  const selectedZone =
    zones.find((z) => z.zone_id === selectedZoneId) ?? null;

  const isDirty = useMemo(() => {
    if (mode === "edit" && selectedZone) {
      if (label.trim() !== selectedZone.label.trim()) {
        return true;
      }
      if (zoneType !== selectedZone.zone_type) {
        return true;
      }
      if (selectedZone.zone_type === "NO_PARKING") {
        const originalThreshold =
          selectedZone.violation_threshold_sec !== null
            ? String(selectedZone.violation_threshold_sec)
            : "60";
        if (thresholdSec.trim() !== originalThreshold) {
          return true;
        }
      }
      return !arePolygonsEqual(polygon, selectedZone.polygon);
    }
    return polygon.length > 0 || label.trim() !== "";
  }, [mode, selectedZone, label, zoneType, thresholdSec, polygon]);

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  const applySelectZone = useCallback((zone: ZoneResponse) => {
    setNotice(null);
    setSubmitError(null);
    setFieldErrors({});
    setMode("edit");
    setSelectedZoneId(zone.zone_id);
    setLabel(zone.label);
    setZoneType(zone.zone_type);
    setThresholdSec(
      zone.violation_threshold_sec !== null
        ? String(zone.violation_threshold_sec)
        : "60",
    );
    resetPolygonHistory(
      zone.polygon.map((pt): NormalizedPoint => [pt[0], pt[1]]),
    );
    setDraftClosed(true);
  }, [resetPolygonHistory]);

  const handleRequestSelectZone = useCallback(
    (zone: ZoneResponse) => {
      if (mode === "edit" && zone.zone_id === selectedZoneId) {
        return;
      }
      if (isDirty) {
        setPendingAction({ type: "select_zone", zone });
        return;
      }
      applySelectZone(zone);
    },
    [mode, selectedZoneId, isDirty, applySelectZone],
  );

  const handleRequestNewZone = useCallback(() => {
    if (isDirty) {
      setPendingAction({ type: "new_zone" });
      return;
    }
    setNotice(null);
    resetForm();
  }, [isDirty, resetForm]);

  const handleRequestSelectCamera = useCallback(
    (nextCameraId: string | null) => {
      if (nextCameraId === selectedCameraId) {
        return;
      }
      if (isDirty) {
        setPendingAction({ type: "select_camera", cameraId: nextCameraId });
        return;
      }
      setNotice(null);
      appliedInitialCameraRef.current = nextCameraId;
      setSelectedCameraId(nextCameraId);
      onCameraChange?.(nextCameraId);
    },
    [selectedCameraId, isDirty, onCameraChange],
  );

  const handleConfirmDiscard = useCallback(() => {
    const action = pendingAction;
    setPendingAction(null);
    if (!action) {
      return;
    }
    if (action.type === "select_zone") {
      applySelectZone(action.zone);
      return;
    }
    if (action.type === "new_zone") {
      setNotice(null);
      resetForm();
      return;
    }
    setNotice(null);
    appliedInitialCameraRef.current = action.cameraId;
    setSelectedCameraId(action.cameraId);
    onCameraChange?.(action.cameraId);
  }, [pendingAction, applySelectZone, resetForm, onCameraChange]);

  const handleAddDraftPoint = useCallback(
    (point: NormalizedPoint) => {
      setNotice(null);
      pushPolygon((prev) => {
        const last = prev[prev.length - 1];
        if (last && Math.hypot(point[0] - last[0], point[1] - last[1]) < 1e-4) {
          return prev;
        }
        return [...prev, point];
      });
    },
    [pushPolygon],
  );

  useEffect(() => {
    if (mode === "draw" && polygon.length < 3 && draftClosed) {
      setDraftClosed(false);
    }
  }, [mode, polygon.length, draftClosed]);

  const handleUndoPolygon = useCallback(() => {
    undoPolygonHistory();
  }, [undoPolygonHistory]);

  const handleRedoPolygon = useCallback(() => {
    redoPolygonHistory();
  }, [redoPolygonHistory]);

  const handleClearDraft = useCallback(() => {
    pushPolygon([]);
    setDraftClosed(false);
  }, [pushPolygon]);

  const handleCloseDraft = useCallback(() => {
    if (polygon.length >= 3) {
      setDraftClosed(true);
    }
  }, [polygon.length]);

  const handleMoveVertex = useCallback(
    (index: number, point: NormalizedPoint) => {
      pushPolygon((prev) =>
        prev.map((existing, i) => (i === index ? point : existing)),
      );
    },
    [pushPolygon],
  );

  const handlePreviewVertex = useCallback(
    (index: number, point: NormalizedPoint) => {
      replacePolygonPreview(
        polygon.map((existing, i) => (i === index ? point : existing)),
      );
    },
    [polygon, replacePolygonPreview],
  );

  const handlePreviewPolygon = useCallback(
    (nextPolygon: NormalizedPoint[]) => {
      replacePolygonPreview(nextPolygon);
    },
    [replacePolygonPreview],
  );

  const handleTranslatePolygon = useCallback(
    (nextPolygon: NormalizedPoint[]) => {
      setNotice(null);
      pushPolygon(nextPolygon);
    },
    [pushPolygon],
  );

  const handleNudgeWholePolygon = useCallback(
    (dx: number, dy: number) => {
      setNotice(null);
      pushPolygon((prev) => translatePolygonClamped(prev, dx, dy));
    },
    [pushPolygon],
  );

  const overlappingSlotLabels = useMemo(() => {
    if (zoneType !== "PARKING_SLOT" || polygon.length < 3) {
      return [];
    }
    return findOverlappingSlotLabels(polygon, zones, selectedZoneId);
  }, [zoneType, polygon, zones, selectedZoneId]);

  const handleInsetPolygon = useCallback(() => {
    setNotice(null);
    const shrunk = insetPolygon(polygon, 0.06);
    if (!arePolygonsEqual(polygon, shrunk)) {
      pushPolygon(shrunk);
    }
  }, [polygon, pushPolygon]);

  const handleDuplicateZone = useCallback(() => {
    if (!selectedZone) {
      return;
    }
    const sourcePolygon =
      polygon.length >= 3
        ? polygon
        : selectedZone.polygon.map((pt): NormalizedPoint => [pt[0], pt[1]]);
    const duplicatedPolygon = duplicatePolygonOffset(sourcePolygon);
    const nextLabel = buildDuplicateLabel(label.trim() || selectedZone.label);

    setNotice(null);
    setSubmitError(null);
    setFieldErrors({});
    setMode("draw");
    setSelectedZoneId(null);
    setLabel(nextLabel);
    setZoneType(selectedZone.zone_type);
    setThresholdSec(
      selectedZone.zone_type === "NO_PARKING" ? thresholdSec : "60",
    );
    resetPolygonHistory(duplicatedPolygon);
    setDraftClosed(true);
  }, [selectedZone, polygon, label, thresholdSec, resetPolygonHistory]);

  const handleRemoveVertex = useCallback(
    (index: number) => {
      pushPolygon((prev) => {
        if (prev.length <= 3) {
          return prev;
        }
        return prev.filter((_, i) => i !== index);
      });
    },
    [pushPolygon],
  );

  const handleAddVertexManual = useCallback(() => {
    pushPolygon((prev) => {
      if (prev.length === 0) {
        return [[0.2, 0.2]];
      }
      const last = prev[prev.length - 1];
      const first = prev[0];
      if (!last || !first) {
        return prev;
      }
      const nextPt: NormalizedPoint = [
        roundNormalized((last[0] + first[0]) / 2 + 0.03),
        roundNormalized((last[1] + first[1]) / 2 + 0.03),
      ];
      return [...prev, nextPt];
    });
  }, [pushPolygon]);

  const handleCreate = useCallback(
    async (payload: ZoneCreateRequest) => {
      if (!selectedCameraId) {
        return;
      }
      const cameraIdAtRequest = selectedCameraId;
      mutationAbortRef.current?.abort();
      const controller = new AbortController();
      mutationAbortRef.current = controller;

      setSaving(true);
      setSubmitError(null);
      setFieldErrors({});
      setNotice(null);
      try {
        const created = await createCameraZone(
          cameraIdAtRequest,
          payload,
          controller.signal,
        );
        if (
          controller.signal.aborted ||
          selectedCameraIdRef.current !== cameraIdAtRequest
        ) {
          return;
        }
        setZones((prev) => [...prev, created]);
        resetForm();
        const message = `Đã tạo vùng "${created.label}".`;
        setNotice(message);
        showToast({ tone: "success", message });
      } catch (err: unknown) {
        if (
          controller.signal.aborted ||
          isAbortError(err) ||
          selectedCameraIdRef.current !== cameraIdAtRequest
        ) {
          return;
        }
        if (isApiError(err)) {
          setSubmitError(err.message);
          setFieldErrors(mapFieldErrors(err));
        } else {
          setSubmitError("Không thể tạo vùng mới. Vui lòng thử lại.");
        }
      } finally {
        if (mutationAbortRef.current === controller) {
          mutationAbortRef.current = null;
          setSaving(false);
        }
      }
    },
    [selectedCameraId, resetForm, showToast],
  );

  const handleUpdate = useCallback(
    async (zoneId: string, payload: ZoneUpdateRequest) => {
      const cameraIdAtRequest = selectedCameraId;
      mutationAbortRef.current?.abort();
      const controller = new AbortController();
      mutationAbortRef.current = controller;

      setSaving(true);
      setSubmitError(null);
      setFieldErrors({});
      setNotice(null);
      try {
        const updated = await updateZone(zoneId, payload, controller.signal);
        if (
          controller.signal.aborted ||
          selectedCameraIdRef.current !== cameraIdAtRequest
        ) {
          return;
        }
        setZones((prev) =>
          prev.map((z) => (z.zone_id === updated.zone_id ? updated : z)),
        );
        applySelectZone(updated);
        const message = `Đã cập nhật vùng "${updated.label}".`;
        setNotice(message);
        showToast({ tone: "success", message });
      } catch (err: unknown) {
        if (
          controller.signal.aborted ||
          isAbortError(err) ||
          selectedCameraIdRef.current !== cameraIdAtRequest
        ) {
          return;
        }
        if (isApiError(err)) {
          setSubmitError(err.message);
          setFieldErrors(mapFieldErrors(err));
        } else {
          setSubmitError("Không thể cập nhật vùng. Vui lòng thử lại.");
        }
      } finally {
        if (mutationAbortRef.current === controller) {
          mutationAbortRef.current = null;
          setSaving(false);
        }
      }
    },
    [selectedCameraId, applySelectZone, showToast],
  );

  const handleDelete = useCallback(
    async (zoneId: string) => {
      const cameraIdAtRequest = selectedCameraId;
      mutationAbortRef.current?.abort();
      const controller = new AbortController();
      mutationAbortRef.current = controller;

      setDeleting(true);
      setSubmitError(null);
      setFieldErrors({});
      setNotice(null);
      try {
        await deleteZone(zoneId, controller.signal);
        if (
          controller.signal.aborted ||
          selectedCameraIdRef.current !== cameraIdAtRequest
        ) {
          return;
        }
        setZones((prev) => prev.filter((z) => z.zone_id !== zoneId));
        resetForm();
        const message =
          "Đã xóa vùng thành công. Lịch sử vi phạm vẫn được giữ nguyên.";
        setNotice(message);
        showToast({ tone: "success", message });
      } catch (err: unknown) {
        if (
          controller.signal.aborted ||
          isAbortError(err) ||
          selectedCameraIdRef.current !== cameraIdAtRequest
        ) {
          return;
        }
        setSubmitError(
          isApiError(err)
            ? err.message
            : "Không thể xóa vùng. Vui lòng thử lại.",
        );
      } finally {
        if (mutationAbortRef.current === controller) {
          mutationAbortRef.current = null;
          setDeleting(false);
        }
      }
    },
    [selectedCameraId, resetForm, showToast],
  );

  const isMutating = saving || deleting;
  const hasSlotZones = zones.some((z) => z.zone_type === "PARKING_SLOT");
  const hasNoParkingZones = zones.some((z) => z.zone_type === "NO_PARKING");
  const hasMultipleZoneTypes = hasSlotZones && hasNoParkingZones;
  const effectiveZoneFilter = hasMultipleZoneTypes ? zoneListFilter : "ALL";
  const filteredZones =
    effectiveZoneFilter === "ALL"
      ? zones
      : zones.filter((z) => z.zone_type === effectiveZoneFilter);

  return (
    <div className="zone-editor">
      <header className="zone-editor__topbar">
        <div className="zone-editor__topbar-left">
          <h1 className="page-header__title">Thiết kế vùng</h1>
          {!loadingCameras && !cameraError && cameras.length > 0 ? (
            <>
              <span
                className="zone-editor__topbar-divider"
                aria-hidden="true"
              />
              <div className="zone-editor__camera-inline">
                <label htmlFor="zone-camera-select" className="sr-only">
                  Camera đang chọn
                </label>
                <select
                  id="zone-camera-select"
                  className="field-select zone-editor__camera-select"
                  value={selectedCameraId ?? ""}
                  disabled={isMutating}
                  onChange={(event) => {
                    handleRequestSelectCamera(event.target.value || null);
                  }}
                >
                  {cameras.map((cam) => (
                    <option key={cam.camera_id} value={cam.camera_id}>
                      {cam.name}
                    </option>
                  ))}
                </select>
                {selectedCamera ? (
                  selectedCamera.enabled ? (
                    <ConnectivityBadge
                      connectivity={selectedCamera.connectivity}
                    />
                  ) : (
                    <StatusBadge
                      tone="unknown"
                      icon={<Pause size={14} aria-hidden="true" />}
                      label="Tạm tắt"
                    />
                  )
                ) : null}
              </div>
            </>
          ) : null}
        </div>

        {!loadingCameras && !cameraError && cameras.length > 0 ? (
          <button
            type="button"
            className={`btn btn--sm${mode === "edit" ? " btn--primary" : ""}`}
            disabled={isMutating}
            onClick={handleRequestNewZone}
          >
            <Plus size={14} aria-hidden="true" />
            <span>Vùng mới</span>
          </button>
        ) : null}
      </header>

      {loadingCameras ? (
        <div aria-busy="true" aria-label="Đang tải danh sách camera">
          <div className="zone-editor__layout">
            <div className="skeleton-block zone-editor__skeleton-canvas" />
            <div className="skeleton-block zone-editor__skeleton-side" />
          </div>
        </div>
      ) : cameraError ? (
        <StatePanel
          variant="error"
          title="Không thể tải danh sách camera"
          description={cameraError}
          action={
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => {
                setCameraReloadToken((prev) => prev + 1);
              }}
            >
              Thử lại
            </button>
          }
        />
      ) : cameras.length === 0 ? (
        <StatePanel
          variant="empty"
          title="Chưa có camera nào để thiết kế vùng"
          description="Hãy cấu hình ít nhất một camera trước khi vẽ vùng đỗ xe."
          action={
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => {
                onNavigate("/health");
              }}
            >
              Đi tới Camera &amp; Hệ thống
            </button>
          }
        />
      ) : (
        <>
          {notice && !hasToastProvider ? (
            <div className="alert-banner alert-banner--success" role="status">
              <CheckCircle2 size={16} aria-hidden="true" />
              <span>{notice}</span>
            </div>
          ) : null}

          {zonesError ? (
            <div className="alert-banner alert-banner--error" role="alert">
              <AlertTriangle size={16} aria-hidden="true" />
              <span>{zonesError}</span>
            </div>
          ) : null}

          <div className="zone-editor__layout">
            <div className="zone-editor__canvas-col">
              <ZoneCanvas
                cameraId={selectedCameraId}
                blobUrl={blobUrl}
                snapshotLoading={snapshotLoading}
                snapshotError={snapshotError}
                snapshotOffline={snapshotOffline}
                zones={zones}
                selectedZoneId={selectedZoneId}
                mode={mode}
                activeZoneType={zoneType}
                draftPolygon={polygon}
                draftClosed={draftClosed}
                canUndo={polygonHistory.canUndo}
                canRedo={polygonHistory.canRedo}
                onSelectZone={handleRequestSelectZone}
                onAddDraftPoint={handleAddDraftPoint}
                onUndo={handleUndoPolygon}
                onRedo={handleRedoPolygon}
                onClearDraft={handleClearDraft}
                onCloseDraft={handleCloseDraft}
                onMoveVertex={handleMoveVertex}
                onPreviewVertex={handlePreviewVertex}
                onPreviewPolygon={handlePreviewPolygon}
                onCommitPolygon={commitPolygonSnapshot}
                onTranslatePolygon={handleTranslatePolygon}
                onReloadSnapshot={() => {
                  setSnapshotReloadToken((prev) => prev + 1);
                }}
              />
            </div>

            <div className="zone-editor__side-col">
              <ZoneForm
                mode={mode}
                selectedZone={selectedZone}
                label={label}
                zoneType={zoneType}
                thresholdSec={thresholdSec}
                polygon={polygon}
                saving={saving}
                deleting={deleting}
                createDisabled={mode === "draw" && snapshotOffline}
                duplicateDisabled={snapshotOffline}
                overlappingSlotLabels={overlappingSlotLabels}
                submitError={submitError}
                fieldErrors={fieldErrors}
                onLabelChange={setLabel}
                onZoneTypeChange={setZoneType}
                onThresholdChange={setThresholdSec}
                onUpdateVertex={handleMoveVertex}
                onNudgeWholePolygon={handleNudgeWholePolygon}
                onInsetPolygon={handleInsetPolygon}
                onRemoveVertex={handleRemoveVertex}
                onAddVertex={handleAddVertexManual}
                onDuplicateZone={handleDuplicateZone}
                onResetSelection={handleRequestNewZone}
                onCreate={handleCreate}
                onUpdate={handleUpdate}
                onDelete={handleDelete}
              />

              <section
                className="card card--compact zone-list"
                aria-label="Danh sách vùng hiện có"
              >
                <div className="zone-list__header">
                  <h2 className="zone-list__title tabular-nums">
                    Các vùng đã lưu ({zones.length})
                  </h2>
                  {hasMultipleZoneTypes ? (
                    <div
                      className="zone-list__filters"
                      role="group"
                      aria-label="Lọc loại vùng"
                    >
                      {(
                        [
                          { value: "ALL", label: "Tất cả" },
                          { value: "PARKING_SLOT", label: "Ô đỗ" },
                          { value: "NO_PARKING", label: "Cấm đỗ" },
                        ] as const
                      ).map((chip) => (
                        <button
                          key={chip.value}
                          type="button"
                          className="zone-list__filter-chip"
                          aria-pressed={effectiveZoneFilter === chip.value}
                          onClick={() => {
                            setZoneListFilter(chip.value);
                          }}
                        >
                          {chip.label}
                        </button>
                      ))}
                    </div>
                  ) : null}
                </div>

                {loadingZones ? (
                  <p className="zone-list__empty">Đang tải danh sách vùng…</p>
                ) : zones.length === 0 ? (
                  <p className="zone-list__empty">
                    Chưa có vùng nào cho camera này.
                  </p>
                ) : (
                  <ul className="zone-list__items">
                    {filteredZones.map((zone) => {
                      const isSelected = zone.zone_id === selectedZoneId;
                      return (
                        <li key={zone.zone_id}>
                          <button
                            type="button"
                            className={`zone-list__button${isSelected ? " zone-list__button--selected" : ""}`}
                            disabled={isMutating}
                            onClick={() => {
                              handleRequestSelectZone(zone);
                            }}
                            aria-pressed={isSelected}
                          >
                            <div className="zone-list__info">
                              <span className="zone-list__label">
                                {zone.label}
                              </span>
                              <span className="zone-list__meta tabular-nums">
                                · {zone.polygon.length} đỉnh
                                {zone.zone_type === "NO_PARKING" &&
                                zone.violation_threshold_sec !== null
                                  ? ` · Quá ${zone.violation_threshold_sec}s`
                                  : ""}
                              </span>
                            </div>
                            {zone.zone_type === "NO_PARKING" ? (
                              <StatusBadge
                                tone="violation"
                                icon={<AlertTriangle size={12} aria-hidden="true" />}
                                label="Vùng cấm đỗ"
                                title="NO_PARKING"
                                dataStatus="NO_PARKING"
                              />
                            ) : (
                              <StatusBadge
                                tone="empty"
                                icon={<Check size={12} aria-hidden="true" />}
                                label="Ô đỗ xe"
                                title="PARKING_SLOT"
                                dataStatus="PARKING_SLOT"
                              />
                            )}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </section>
            </div>
          </div>
        </>
      )}

      <ConfirmDialog
        open={pendingAction !== null}
        title="Bỏ thay đổi chưa lưu?"
        message="Bạn có thay đổi chưa được lưu trên vùng hiện tại. Nếu tiếp tục, các thay đổi này sẽ bị hủy bỏ."
        confirmLabel="Bỏ thay đổi"
        cancelLabel="Tiếp tục chỉnh sửa"
        danger
        onCancel={() => {
          setPendingAction(null);
        }}
        onConfirm={handleConfirmDiscard}
      />
    </div>
  );
}
