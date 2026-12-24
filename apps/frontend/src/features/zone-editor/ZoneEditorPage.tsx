import { useCallback, useEffect, useRef, useState } from "react";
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
import type { AppRoute } from "../../components/AppShell";
import { StatePanel } from "../../components/StatePanel";
import { ConnectivityBadge, StatusBadge } from "../../components/StatusBadge";
import { roundNormalized } from "../../lib/geometry";
import { ZoneCanvas, type ZoneEditorMode } from "./ZoneCanvas";
import { ZoneForm } from "./ZoneForm";
import "./zone-editor.css";

export interface ZoneEditorPageProps {
  onNavigate: (route: AppRoute) => void;
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

export function ZoneEditorPage({ onNavigate }: ZoneEditorPageProps) {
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
  const [polygon, setPolygon] = useState<NormalizedPoint[]>([]);
  const [draftClosed, setDraftClosed] = useState(false);

  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState<string | null>(null);

  const activeBlobUrlRef = useRef<string | null>(null);

  const revokeBlobUrl = useCallback(() => {
    if (activeBlobUrlRef.current) {
      URL.revokeObjectURL(activeBlobUrlRef.current);
      activeBlobUrlRef.current = null;
    }
    setBlobUrl(null);
  }, []);

  const resetForm = useCallback(() => {
    setMode("draw");
    setSelectedZoneId(null);
    setLabel("");
    setZoneType("PARKING_SLOT");
    setThresholdSec("60");
    setPolygon([]);
    setDraftClosed(false);
    setSubmitError(null);
    setFieldErrors({});
  }, []);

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
      if (activeBlobUrlRef.current) {
        URL.revokeObjectURL(activeBlobUrlRef.current);
        activeBlobUrlRef.current = null;
      }
    };
  }, [selectedCameraId, snapshotReloadToken, revokeBlobUrl]);

  const selectedCamera =
    cameras.find((cam) => cam.camera_id === selectedCameraId) ?? null;
  const selectedZone =
    zones.find((z) => z.zone_id === selectedZoneId) ?? null;

  const handleSelectZone = useCallback((zone: ZoneResponse) => {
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
    setPolygon(zone.polygon.map((pt): NormalizedPoint => [pt[0], pt[1]]));
    setDraftClosed(true);
  }, []);

  const handleAddDraftPoint = useCallback((point: NormalizedPoint) => {
    setNotice(null);
    setPolygon((prev) => [...prev, point]);
  }, []);

  const handleUndoDraftPoint = useCallback(() => {
    setPolygon((prev) => prev.slice(0, -1));
  }, []);

  const handleClearDraft = useCallback(() => {
    setPolygon([]);
    setDraftClosed(false);
  }, []);

  const handleCloseDraft = useCallback(() => {
    setPolygon((prev) => {
      if (prev.length >= 3) {
        setDraftClosed(true);
      }
      return prev;
    });
  }, []);

  const handleMoveVertex = useCallback(
    (index: number, point: NormalizedPoint) => {
      setPolygon((prev) =>
        prev.map((existing, i) => (i === index ? point : existing)),
      );
    },
    [],
  );

  const handleRemoveVertex = useCallback((index: number) => {
    setPolygon((prev) => {
      if (prev.length <= 3) {
        return prev;
      }
      return prev.filter((_, i) => i !== index);
    });
  }, []);

  const handleAddVertexManual = useCallback(() => {
    setPolygon((prev) => {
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
  }, []);

  const handleCreate = useCallback(
    async (payload: ZoneCreateRequest) => {
      if (!selectedCameraId) {
        return;
      }
      setSaving(true);
      setSubmitError(null);
      setFieldErrors({});
      setNotice(null);
      try {
        const created = await createCameraZone(selectedCameraId, payload);
        setZones((prev) => [...prev, created]);
        resetForm();
        setNotice(`Đã tạo vùng "${created.label}".`);
      } catch (err: unknown) {
        if (isApiError(err)) {
          setSubmitError(err.message);
          setFieldErrors(mapFieldErrors(err));
        } else {
          setSubmitError("Không thể tạo vùng mới. Vui lòng thử lại.");
        }
      } finally {
        setSaving(false);
      }
    },
    [selectedCameraId, resetForm],
  );

  const handleUpdate = useCallback(
    async (zoneId: string, payload: ZoneUpdateRequest) => {
      setSaving(true);
      setSubmitError(null);
      setFieldErrors({});
      setNotice(null);
      try {
        const updated = await updateZone(zoneId, payload);
        setZones((prev) =>
          prev.map((z) => (z.zone_id === updated.zone_id ? updated : z)),
        );
        handleSelectZone(updated);
        setNotice(`Đã cập nhật vùng "${updated.label}".`);
      } catch (err: unknown) {
        if (isApiError(err)) {
          setSubmitError(err.message);
          setFieldErrors(mapFieldErrors(err));
        } else {
          setSubmitError("Không thể cập nhật vùng. Vui lòng thử lại.");
        }
      } finally {
        setSaving(false);
      }
    },
    [handleSelectZone],
  );

  const handleDelete = useCallback(
    async (zoneId: string) => {
      setDeleting(true);
      setSubmitError(null);
      setFieldErrors({});
      setNotice(null);
      try {
        await deleteZone(zoneId);
        setZones((prev) => prev.filter((z) => z.zone_id !== zoneId));
        resetForm();
        setNotice("Đã xóa vùng thành công. Lịch sử vi phạm vẫn được giữ nguyên.");
      } catch (err: unknown) {
        setSubmitError(
          isApiError(err)
            ? err.message
            : "Không thể xóa vùng. Vui lòng thử lại.",
        );
      } finally {
        setDeleting(false);
      }
    },
    [resetForm],
  );

  return (
    <div className="zone-editor">
      <header className="page-header">
        <div>
          <h1 className="page-header__title">Thiết kế vùng</h1>
          <p className="page-header__subtitle">
            Vẽ và quản lý đa giác ô đỗ xe (PARKING_SLOT) và vùng cấm đỗ
            (NO_PARKING) theo tọa độ chuẩn hóa [0..1].
          </p>
        </div>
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
          <div className="card card--compact zone-editor__toolbar">
            <div className="zone-editor__camera-picker">
              <div className="field-group">
                <label htmlFor="zone-camera-select" className="field-label">
                  Camera đang chọn
                </label>
                <select
                  id="zone-camera-select"
                  className="field-select"
                  value={selectedCameraId ?? ""}
                  onChange={(event) => {
                    setNotice(null);
                    setSelectedCameraId(event.target.value || null);
                  }}
                >
                  {cameras.map((cam) => (
                    <option key={cam.camera_id} value={cam.camera_id}>
                      {cam.name}
                    </option>
                  ))}
                </select>
              </div>
              {selectedCamera ? (
                selectedCamera.enabled ? (
                  <ConnectivityBadge connectivity={selectedCamera.connectivity} />
                ) : (
                  <StatusBadge tone="unknown" symbol="❚❚" label="Tạm tắt" />
                )
              ) : null}
            </div>

            <button
              type="button"
              className="btn btn--sm"
              onClick={() => {
                setNotice(null);
                resetForm();
              }}
            >
              Vùng mới
            </button>
          </div>

          {notice ? (
            <div className="alert-banner alert-banner--success" role="status">
              ✓ {notice}
            </div>
          ) : null}

          {zonesError ? (
            <div className="alert-banner alert-banner--error" role="alert">
              ! {zonesError}
            </div>
          ) : null}

          <div className="zone-editor__layout">
            <div className="zone-editor__canvas-col">
              <ZoneCanvas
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
                onSelectZone={handleSelectZone}
                onAddDraftPoint={handleAddDraftPoint}
                onUndoDraftPoint={handleUndoDraftPoint}
                onClearDraft={handleClearDraft}
                onCloseDraft={handleCloseDraft}
                onMoveVertex={handleMoveVertex}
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
                submitError={submitError}
                fieldErrors={fieldErrors}
                onLabelChange={setLabel}
                onZoneTypeChange={setZoneType}
                onThresholdChange={setThresholdSec}
                onUpdateVertex={handleMoveVertex}
                onRemoveVertex={handleRemoveVertex}
                onAddVertex={handleAddVertexManual}
                onResetSelection={() => {
                  setNotice(null);
                  resetForm();
                }}
                onCreate={handleCreate}
                onUpdate={handleUpdate}
                onDelete={handleDelete}
              />

              <section className="card zone-list" aria-label="Danh sách vùng hiện có">
                <div className="zone-list__header">
                  <h2 className="zone-list__title">
                    Các vùng đã lưu ({zones.length})
                  </h2>
                </div>

                {loadingZones ? (
                  <p className="zone-list__empty">Đang tải danh sách vùng…</p>
                ) : zones.length === 0 ? (
                  <p className="zone-list__empty">
                    Chưa có vùng nào cho camera này.
                  </p>
                ) : (
                  <ul className="zone-list__items">
                    {zones.map((zone) => {
                      const isSelected = zone.zone_id === selectedZoneId;
                      return (
                        <li key={zone.zone_id}>
                          <button
                            type="button"
                            className={`zone-list__button${isSelected ? " zone-list__button--selected" : ""}`}
                            onClick={() => {
                              handleSelectZone(zone);
                            }}
                            aria-pressed={isSelected}
                          >
                            <div className="zone-list__info">
                              <span className="zone-list__label">
                                {zone.label}
                              </span>
                              <span className="zone-list__meta">
                                {zone.polygon.length} đỉnh
                                {zone.zone_type === "NO_PARKING" &&
                                zone.violation_threshold_sec !== null
                                  ? ` · T = ${zone.violation_threshold_sec}s`
                                  : ""}
                              </span>
                            </div>
                            {zone.zone_type === "NO_PARKING" ? (
                              <StatusBadge
                                tone="violation"
                                symbol="!"
                                label="NO_PARKING"
                              />
                            ) : (
                              <StatusBadge
                                tone="empty"
                                symbol="✓"
                                label="PARKING_SLOT"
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
    </div>
  );
}
