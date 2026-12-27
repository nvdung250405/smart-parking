import {
  AlertTriangle,
  Pause,
  Pencil,
  Pentagon,
  Play,
  Trash2,
} from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import {
  createCamera,
  deleteCamera,
  isApiError,
  mapFieldErrors,
  updateCamera,
} from "../../api/client";
import type {
  CameraCreateRequest,
  CameraHealthItem,
  CameraResponse,
  CameraUpdateRequest,
  SourceType,
} from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { FieldError } from "../../components/FieldError";
import { StatePanel } from "../../components/StatePanel";
import { ConnectivityBadge } from "../../components/StatusBadge";
import { useToast } from "../../components/ToastProvider";
import { isAbortError } from "../../lib/errors";
import { formatLocalTime } from "../../lib/format";

export interface CameraManagerProps {
  cameras: CameraResponse[];
  healthByCameraId: Map<string, CameraHealthItem>;
  loading: boolean;
  error: string | null;
  onReload: () => void;
  onChanged: () => void;
  onDirtyChange?: ((dirty: boolean) => void) | undefined;
  onEditZones?: ((cameraId: string) => void) | undefined;
}

interface CameraFormState {
  name: string;
  sourceType: SourceType;
  sourceUri: string;
  loopEnabled: boolean;
  enabled: boolean;
}

type ConfirmAction =
  | { kind: "delete"; camera: CameraResponse }
  | { kind: "disable"; camera: CameraResponse };

type PendingFormAction =
  | { kind: "close" }
  | { kind: "create" }
  | { kind: "edit"; camera: CameraResponse };

const EMPTY_FORM: CameraFormState = {
  name: "",
  sourceType: "RTSP",
  sourceUri: "",
  loopEnabled: false,
  enabled: true,
};

function formatSourcePathDisplay(
  maskedUri: string,
  sourceType: SourceType,
): string {
  if (sourceType !== "VIDEO_FILE" || maskedUri.length <= 42) {
    return maskedUri;
  }
  const sep = maskedUri.includes("\\") ? "\\" : "/";
  const parts = maskedUri.split(/[\\/]+/).filter(Boolean);
  if (parts.length >= 3) {
    const tail = parts.slice(-2).join(sep);
    return `…${sep}${tail}`;
  }
  return maskedUri;
}

function validateCameraForm(
  form: CameraFormState,
  editingCamera: CameraResponse | null,
): Record<string, string> {
  const errors: Record<string, string> = {};
  const trimmedName = form.name.trim();
  const trimmedUri = form.sourceUri.trim();
  const isEditing = editingCamera !== null;
  const sourceTypeChanged =
    editingCamera !== null && form.sourceType !== editingCamera.source_type;

  if (!trimmedName) {
    errors.name = "Tên camera không được để trống.";
  }

  if ((!isEditing || sourceTypeChanged) && !trimmedUri) {
    errors.source_uri = sourceTypeChanged
      ? "Vui lòng nhập đường dẫn camera mới khi đổi loại nguồn."
      : "Đường dẫn camera không được để trống.";
  } else if (trimmedUri) {
    if (form.sourceType === "RTSP") {
      if (!/^rtsps?:\/\//i.test(trimmedUri)) {
        errors.source_uri =
          "Đường dẫn RTSP phải bắt đầu bằng rtsp:// hoặc rtsps://.";
      }
    } else if (trimmedUri.includes("://")) {
      errors.source_uri =
        "Đường dẫn tệp video cục bộ không được chứa tiền tố URL (://).";
    } else if (!/\.(mp4|mkv|avi)$/i.test(trimmedUri)) {
      errors.source_uri =
        "Đường dẫn tệp video phải có phần mở rộng .mp4, .mkv hoặc .avi.";
    }
  }

  return errors;
}

function isCameraFormDirty(
  formOpen: boolean,
  form: CameraFormState,
  editingCamera: CameraResponse | null,
): boolean {
  if (!formOpen) {
    return false;
  }
  if (editingCamera) {
    return (
      form.name.trim() !== editingCamera.name.trim() ||
      form.sourceType !== editingCamera.source_type ||
      form.sourceUri.trim() !== "" ||
      form.loopEnabled !== editingCamera.loop_enabled ||
      form.enabled !== editingCamera.enabled
    );
  }
  return (
    form.name.trim() !== "" ||
    form.sourceUri.trim() !== "" ||
    form.sourceType !== EMPTY_FORM.sourceType ||
    form.loopEnabled !== EMPTY_FORM.loopEnabled ||
    form.enabled !== EMPTY_FORM.enabled
  );
}

export function CameraManager({
  cameras,
  healthByCameraId,
  loading,
  error,
  onReload,
  onChanged,
  onDirtyChange,
  onEditZones,
}: CameraManagerProps) {
  const { showToast, hasProvider: hasToastProvider } = useToast();
  const [formOpen, setFormOpen] = useState(false);
  const [editingCamera, setEditingCamera] = useState<CameraResponse | null>(
    null,
  );
  const [form, setForm] = useState<CameraFormState>(EMPTY_FORM);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [actionBanner, setActionBanner] = useState<{
    tone: "success" | "error";
    message: string;
  } | null>(null);
  const [saving, setSaving] = useState(false);
  const [confirmAction, setConfirmAction] = useState<ConfirmAction | null>(
    null,
  );
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [pendingFormAction, setPendingFormAction] =
    useState<PendingFormAction | null>(null);
  const [enablingCameraIds, setEnablingCameraIds] = useState<
    ReadonlySet<string>
  >(() => new Set());

  const formAbortRef = useRef<AbortController | null>(null);
  const confirmAbortRef = useRef<AbortController | null>(null);
  const enableAbortMapRef = useRef<Map<string, AbortController>>(new Map());

  useEffect(() => {
    const enableControllers = enableAbortMapRef.current;
    return () => {
      formAbortRef.current?.abort();
      confirmAbortRef.current?.abort();
      for (const controller of enableControllers.values()) {
        controller.abort();
      }
      enableControllers.clear();
    };
  }, []);

  useEffect(() => {
    if (
      !loading &&
      editingCamera &&
      !cameras.some((cam) => cam.camera_id === editingCamera.camera_id)
    ) {
      formAbortRef.current?.abort();
      formAbortRef.current = null;
      setSaving(false);
      setFormOpen(false);
      setEditingCamera(null);
      setForm(EMPTY_FORM);
      setFieldErrors({});
      setFormError(null);
      setPendingFormAction(null);
    }
  }, [cameras, editingCamera, loading]);

  const formDirty = isCameraFormDirty(formOpen, form, editingCamera);

  useEffect(() => {
    onDirtyChange?.(formDirty);
  }, [formDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  const applyOpenCreateForm = (): void => {
    setEditingCamera(null);
    setForm(EMPTY_FORM);
    setFieldErrors({});
    setFormError(null);
    setActionBanner(null);
    setFormOpen(true);
  };

  const applyOpenEditForm = (camera: CameraResponse): void => {
    setEditingCamera(camera);
    setForm({
      name: camera.name,
      sourceType: camera.source_type,
      sourceUri: "",
      loopEnabled: camera.loop_enabled,
      enabled: camera.enabled,
    });
    setFieldErrors({});
    setFormError(null);
    setActionBanner(null);
    setFormOpen(true);
  };

  const applyCloseForm = (): void => {
    if (saving) {
      return;
    }
    setFormOpen(false);
    setEditingCamera(null);
    setForm(EMPTY_FORM);
    setFieldErrors({});
    setFormError(null);
  };

  const openCreateForm = (): void => {
    if (formDirty) {
      setPendingFormAction({ kind: "create" });
      return;
    }
    applyOpenCreateForm();
  };

  const openEditForm = (camera: CameraResponse): void => {
    if (formOpen && editingCamera?.camera_id === camera.camera_id) {
      return;
    }
    if (formDirty) {
      setPendingFormAction({ kind: "edit", camera });
      return;
    }
    applyOpenEditForm(camera);
  };

  const closeForm = (): void => {
    if (saving) {
      return;
    }
    if (formDirty) {
      setPendingFormAction({ kind: "close" });
      return;
    }
    applyCloseForm();
  };

  const handleConfirmDiscardForm = (): void => {
    const action = pendingFormAction;
    setPendingFormAction(null);
    if (!action) {
      return;
    }
    if (action.kind === "close") {
      applyCloseForm();
      return;
    }
    if (action.kind === "create") {
      applyOpenCreateForm();
      return;
    }
    applyOpenEditForm(action.camera);
  };

  const clearFieldError = (field: string): void => {
    setFieldErrors((prev) => {
      if (!prev[field]) {
        return prev;
      }
      const next = { ...prev };
      delete next[field];
      return next;
    });
  };

  const handleSubmit = async (
    event: FormEvent<HTMLFormElement>,
  ): Promise<void> => {
    event.preventDefault();
    const isEditing = editingCamera !== null;
    const validationErrors = validateCameraForm(form, editingCamera);
    if (Object.keys(validationErrors).length > 0) {
      setFieldErrors(validationErrors);
      setFormError("Vui lòng kiểm tra lại thông tin camera.");
      return;
    }

    formAbortRef.current?.abort();
    const controller = new AbortController();
    formAbortRef.current = controller;

    setSaving(true);
    setFieldErrors({});
    setFormError(null);
    setActionBanner(null);

    try {
      if (isEditing) {
        const payload: CameraUpdateRequest = {
          name: form.name.trim(),
          source_type: form.sourceType,
          loop_enabled: form.loopEnabled,
          enabled: form.enabled,
        };
        const trimmedUri = form.sourceUri.trim();
        if (trimmedUri) {
          payload.source_uri = trimmedUri;
        }
        const updated = await updateCamera(
          editingCamera.camera_id,
          payload,
          controller.signal,
        );
        if (controller.signal.aborted) {
          return;
        }
        const message = `Đã cập nhật camera "${updated.name}".`;
        setActionBanner({ tone: "success", message });
        showToast({ tone: "success", message });
      } else {
        const payload: CameraCreateRequest = {
          name: form.name.trim(),
          source_type: form.sourceType,
          source_uri: form.sourceUri.trim(),
          loop_enabled: form.loopEnabled,
          enabled: form.enabled,
        };
        const created = await createCamera(payload, controller.signal);
        if (controller.signal.aborted) {
          return;
        }
        const message = `Đã thêm camera "${created.name}".`;
        setActionBanner({ tone: "success", message });
        showToast({ tone: "success", message });
      }
      setFormOpen(false);
      setEditingCamera(null);
      setForm(EMPTY_FORM);
      onChanged();
    } catch (err: unknown) {
      if (controller.signal.aborted || isAbortError(err)) {
        return;
      }
      if (isApiError(err)) {
        const mapped = mapFieldErrors(err);
        if (err.errorCode === "DUPLICATE_NAME" && !mapped.name) {
          mapped.name = err.message;
        }
        setFieldErrors(mapped);
        setFormError(err.message);
      } else {
        setFormError("Không thể lưu cấu hình camera. Vui lòng thử lại.");
      }
    } finally {
      if (formAbortRef.current === controller) {
        formAbortRef.current = null;
        setSaving(false);
      }
    }
  };

  const handleEnableCamera = async (camera: CameraResponse): Promise<void> => {
    if (enablingCameraIds.has(camera.camera_id)) {
      return;
    }
    const controller = new AbortController();
    enableAbortMapRef.current.set(camera.camera_id, controller);
    setEnablingCameraIds((prev) => {
      const next = new Set(prev);
      next.add(camera.camera_id);
      return next;
    });

    setActionBanner(null);
    try {
      const updated = await updateCamera(
        camera.camera_id,
        { enabled: true },
        controller.signal,
      );
      if (controller.signal.aborted) {
        return;
      }
      const message = `Đã kích hoạt lại camera "${updated.name}".`;
      setActionBanner({ tone: "success", message });
      showToast({ tone: "success", message });
      onChanged();
    } catch (err: unknown) {
      if (controller.signal.aborted || isAbortError(err)) {
        return;
      }
      setActionBanner({
        tone: "error",
        message: isApiError(err)
          ? err.message
          : "Không thể kích hoạt camera. Vui lòng thử lại.",
      });
    } finally {
      if (enableAbortMapRef.current.get(camera.camera_id) === controller) {
        enableAbortMapRef.current.delete(camera.camera_id);
      }
      if (!controller.signal.aborted) {
        setEnablingCameraIds((prev) => {
          const next = new Set(prev);
          next.delete(camera.camera_id);
          return next;
        });
      }
    }
  };

  const handleConfirm = async (): Promise<void> => {
    if (!confirmAction) {
      return;
    }
    confirmAbortRef.current?.abort();
    const controller = new AbortController();
    confirmAbortRef.current = controller;

    setConfirmBusy(true);
    setActionBanner(null);

    try {
      if (confirmAction.kind === "delete") {
        await deleteCamera(confirmAction.camera.camera_id, controller.signal);
        if (controller.signal.aborted) {
          return;
        }
        if (editingCamera?.camera_id === confirmAction.camera.camera_id) {
          formAbortRef.current?.abort();
          formAbortRef.current = null;
          setSaving(false);
          setFormOpen(false);
          setEditingCamera(null);
          setForm(EMPTY_FORM);
          setFieldErrors({});
          setFormError(null);
        }
        const message = `Đã xóa camera "${confirmAction.camera.name}". Lịch sử vi phạm vẫn được giữ nguyên.`;
        setActionBanner({ tone: "success", message });
        showToast({ tone: "success", message });
      } else {
        await updateCamera(
          confirmAction.camera.camera_id,
          { enabled: false },
          controller.signal,
        );
        if (controller.signal.aborted) {
          return;
        }
        const message = `Đã tạm tắt camera "${confirmAction.camera.name}". Lịch sử vi phạm vẫn được giữ nguyên.`;
        setActionBanner({ tone: "success", message });
        showToast({ tone: "success", message });
      }
      setConfirmAction(null);
      onChanged();
    } catch (err: unknown) {
      if (controller.signal.aborted || isAbortError(err)) {
        return;
      }
      setActionBanner({
        tone: "error",
        message: isApiError(err)
          ? err.message
          : "Không thể thực hiện thao tác trên camera. Vui lòng thử lại.",
      });
      setConfirmAction(null);
    } finally {
      if (confirmAbortRef.current === controller) {
        confirmAbortRef.current = null;
        setConfirmBusy(false);
      }
    }
  };

  const dialogTitle =
    confirmAction?.kind === "delete"
      ? `Xóa camera "${confirmAction.camera.name}"?`
      : confirmAction
        ? `Tạm tắt camera "${confirmAction.camera.name}"?`
        : "";

  const dialogMessage =
    confirmAction?.kind === "delete"
      ? `Camera "${confirmAction.camera.name}" sẽ bị xóa khỏi danh sách giám sát. Toàn bộ lịch sử vi phạm đã ghi nhận vẫn được giữ nguyên.`
      : confirmAction
        ? `Camera "${confirmAction.camera.name}" sẽ ngừng xử lý khung hình cho tới khi được bật lại. Toàn bộ lịch sử vi phạm đã ghi nhận vẫn được giữ nguyên.`
        : "";

  return (
    <section className="card" aria-label="Quản lý camera">
      <div className="section-header">
        <div>
          <h2 className="section-header__title">Danh sách camera</h2>
          <p className="section-header__subtitle">
            Mật khẩu trong đường dẫn camera luôn được ẩn tự động khi hiển thị.
          </p>
        </div>
        <button
          type="button"
          className="btn btn--primary"
          onClick={openCreateForm}
        >
          Thêm camera
        </button>
      </div>

      {actionBanner &&
      (actionBanner.tone === "error" || !hasToastProvider) ? (
        <div
          className={`alert-banner alert-banner--${actionBanner.tone} alert-banner--spaced-bottom`}
          role={actionBanner.tone === "error" ? "alert" : "status"}
        >
          {actionBanner.message}
        </div>
      ) : null}

      {formOpen ? (
        <form
          className="camera-form"
          onSubmit={(event) => {
            void handleSubmit(event);
          }}
          noValidate
          aria-label={editingCamera ? "Chỉnh sửa camera" : "Thêm camera mới"}
        >
          {formError ? (
            <div
              className="alert-banner alert-banner--error camera-form__full"
              role="alert"
            >
              {formError}
            </div>
          ) : null}

          <div className="field-group">
            <label className="field-label" htmlFor="camera-name">
              Tên camera
            </label>
            <input
              id="camera-name"
              type="text"
              className="field-input"
              value={form.name}
              aria-invalid={Boolean(fieldErrors.name)}
              aria-describedby={fieldErrors.name ? "camera-name-error" : undefined}
              onChange={(event) => {
                setForm((prev) => ({ ...prev, name: event.target.value }));
                clearFieldError("name");
              }}
              placeholder="Ví dụ: Cổng A - Làn vào"
            />
            <FieldError id="camera-name-error" message={fieldErrors.name} />
          </div>

          <div className="field-group">
            <label className="field-label" htmlFor="camera-source-type">
              Loại nguồn
            </label>
            <select
              id="camera-source-type"
              className="field-select"
              value={form.sourceType}
              aria-invalid={Boolean(fieldErrors.source_type)}
              onChange={(event) => {
                setForm((prev) => ({
                  ...prev,
                  sourceType: event.target.value as SourceType,
                }));
                clearFieldError("source_type");
                clearFieldError("source_uri");
              }}
            >
              <option value="RTSP">Luồng RTSP</option>
              <option value="VIDEO_FILE">Tệp video cục bộ</option>
            </select>
            <FieldError
              id="camera-source-type-error"
              message={fieldErrors.source_type}
            />
          </div>

          <div className="field-group camera-form__full">
            <label className="field-label" htmlFor="camera-source-uri">
              Đường dẫn camera (RTSP) hoặc tệp video
            </label>
            <input
              id="camera-source-uri"
              type="text"
              className="field-input mono"
              value={form.sourceUri}
              autoComplete="off"
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              aria-invalid={Boolean(fieldErrors.source_uri)}
              aria-describedby={
                fieldErrors.source_uri
                  ? "camera-source-uri-error camera-source-uri-hint"
                  : "camera-source-uri-hint"
              }
              onChange={(event) => {
                setForm((prev) => ({ ...prev, sourceUri: event.target.value }));
                clearFieldError("source_uri");
              }}
              placeholder={
                form.sourceType === "RTSP"
                  ? "rtsp://host:554/stream"
                  : "C:/videos/sample.mp4"
              }
            />
            <span id="camera-source-uri-hint" className="field-hint">
              {editingCamera
                ? `Hiện tại: ${editingCamera.source_uri_masked}. Để trống nếu giữ nguyên nguồn cũ. `
                : ""}
              Hỗ trợ rtsp://, rtsps:// hoặc tệp .mp4, .mkv, .avi.
            </span>
            <FieldError
              id="camera-source-uri-error"
              message={fieldErrors.source_uri}
            />
          </div>

          <div className="camera-form__full camera-form__checkboxes">
            <label
              className={`checkbox-row${form.sourceType === "RTSP" ? " checkbox-row--muted" : ""}`}
            >
              <input
                type="checkbox"
                checked={form.loopEnabled}
                onChange={(event) => {
                  setForm((prev) => ({
                    ...prev,
                    loopEnabled: event.target.checked,
                  }));
                }}
              />
              <span>Tự động lặp lại tệp video khi phát hết</span>
            </label>

            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={form.enabled}
                onChange={(event) => {
                  setForm((prev) => ({
                    ...prev,
                    enabled: event.target.checked,
                  }));
                }}
              />
              <span>Kích hoạt giám sát</span>
            </label>
          </div>

          <div className="camera-form__actions">
            <button
              type="button"
              className="btn"
              disabled={saving}
              onClick={closeForm}
            >
              Hủy
            </button>
            <button
              type="submit"
              className="btn btn--primary"
              disabled={saving}
            >
              {saving
                ? "Đang lưu…"
                : editingCamera
                  ? "Lưu thay đổi"
                  : "Tạo camera"}
            </button>
          </div>
        </form>
      ) : null}

      {loading ? (
        <StatePanel
          variant="loading"
          title="Đang tải danh sách camera…"
          description="Vui lòng chờ trong giây lát."
        />
      ) : null}

      {!loading && error ? (
        <StatePanel
          variant="error"
          title="Không thể tải danh sách camera"
          description={error}
          action={
            <button
              type="button"
              className="btn btn--primary"
              onClick={onReload}
            >
              Thử lại
            </button>
          }
        />
      ) : null}

      {!loading && !error && cameras.length === 0 ? (
        <StatePanel
          variant="empty"
          title="Chưa có camera nào"
          description="Thêm camera RTSP hoặc tệp video cục bộ để bắt đầu giám sát bãi đỗ."
          action={
            <button
              type="button"
              className="btn btn--primary"
              onClick={openCreateForm}
            >
              Thêm camera đầu tiên
            </button>
          }
        />
      ) : null}

      {!loading && !error && cameras.length > 0 ? (
        <div className="data-table-wrap">
          <table className="data-table camera-table">
            <thead>
              <tr>
                <th scope="col">Camera &amp; Nguồn</th>
                <th scope="col">Kết nối</th>
                <th
                  scope="col"
                  className="camera-num-cell"
                  title="Số khung hình xử lý mỗi giây (FPS)"
                >
                  Tốc độ
                </th>
                <th scope="col" className="camera-num-cell">
                  Xử lý / khung
                </th>
                <th scope="col">Khung cuối</th>
                <th scope="col" className="camera-actions-head">
                  Thao tác
                </th>
              </tr>
            </thead>
            <tbody>
              {cameras.map((cam) => {
                const health = healthByCameraId.get(cam.camera_id);
                const lastFrameAt = health?.last_frame_at ?? cam.last_frame_at;
                const lastError =
                  health?.last_error_message ?? cam.last_error_message;
                const isEnabling = enablingCameraIds.has(cam.camera_id);
                return (
                  <tr key={cam.camera_id}>
                    <td className="camera-source-cell">
                      <div className="camera-cell__head">
                        <span className="camera-cell__name">{cam.name}</span>
                        <span
                          className="camera-type-pill"
                          title={cam.source_type}
                        >
                          {cam.source_type === "VIDEO_FILE"
                            ? "Tệp video"
                            : "RTSP"}
                        </span>
                        {!cam.enabled ? (
                          <span className="camera-disabled-label">
                            (Đang tạm tắt)
                          </span>
                        ) : null}
                      </div>
                      <div
                        className="camera-source-path mono"
                        title={cam.source_uri_masked}
                      >
                        {formatSourcePathDisplay(
                          cam.source_uri_masked,
                          cam.source_type,
                        )}
                      </div>
                      {lastError !== null ? (
                        <div className="camera-error-inline" role="note">
                          <AlertTriangle size={13} aria-hidden="true" />
                          <span>{lastError}</span>
                        </div>
                      ) : null}
                    </td>
                    <td className="camera-connectivity-cell">
                      <ConnectivityBadge
                        connectivity={health?.connectivity ?? cam.connectivity}
                      />
                    </td>
                    <td className="mono tabular-nums camera-num-cell">
                      {health ? `${health.fps.toFixed(1)}/s` : "—"}
                    </td>
                    <td className="mono tabular-nums camera-num-cell">
                      {health ? `${health.inference_ms.toFixed(1)} ms` : "—"}
                    </td>
                    <td className="tabular-nums camera-time-cell">
                      {formatLocalTime(lastFrameAt)}
                    </td>
                    <td className="camera-actions-cell">
                      <div className="camera-actions">
                        {onEditZones ? (
                          <button
                            type="button"
                            className="btn btn--sm camera-action-zone-btn"
                            aria-label="Thiết kế vùng"
                            title="Thiết kế vùng"
                            onClick={() => {
                              onEditZones(cam.camera_id);
                            }}
                          >
                            <Pentagon size={13} aria-hidden="true" />
                            <span>Vùng</span>
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className="btn btn--sm camera-action-icon-btn"
                          aria-label="Sửa"
                          title="Sửa camera"
                          onClick={() => {
                            openEditForm(cam);
                          }}
                        >
                          <Pencil size={14} aria-hidden="true" />
                        </button>
                        {cam.enabled ? (
                          <button
                            type="button"
                            className="btn btn--sm camera-action-icon-btn"
                            aria-label="Tạm tắt"
                            title="Tạm tắt camera"
                            onClick={() => {
                              setConfirmAction({
                                kind: "disable",
                                camera: cam,
                              });
                            }}
                          >
                            <Pause size={14} aria-hidden="true" />
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="btn btn--sm camera-action-icon-btn"
                            aria-label={isEnabling ? "Đang bật…" : "Bật lại"}
                            title="Bật lại camera"
                            disabled={isEnabling}
                            onClick={() => {
                              void handleEnableCamera(cam);
                            }}
                          >
                            <Play size={14} aria-hidden="true" />
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn--sm camera-action-icon-btn btn--danger-ghost"
                          aria-label="Xóa"
                          title="Xóa camera"
                          onClick={() => {
                            setConfirmAction({
                              kind: "delete",
                              camera: cam,
                            });
                          }}
                        >
                          <Trash2 size={14} aria-hidden="true" />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}

      <ConfirmDialog
        open={confirmAction !== null}
        title={dialogTitle}
        message={dialogMessage}
        subject={confirmAction?.camera.name}
        confirmLabel={
          confirmAction?.kind === "delete" ? "Xác nhận xóa" : "Xác nhận tắt"
        }
        danger={confirmAction?.kind === "delete"}
        busy={confirmBusy}
        onConfirm={() => {
          void handleConfirm();
        }}
        onCancel={() => {
          if (!confirmBusy) {
            setConfirmAction(null);
          }
        }}
      />

      <ConfirmDialog
        open={pendingFormAction !== null}
        title="Bỏ thông tin camera chưa lưu?"
        message="Bạn đang có thay đổi chưa lưu trong biểu mẫu camera. Nếu tiếp tục, các thông tin vừa nhập sẽ bị hủy bỏ."
        subject={editingCamera?.name || form.name.trim() || undefined}
        confirmLabel="Bỏ thay đổi"
        cancelLabel="Tiếp tục chỉnh sửa"
        danger
        onCancel={() => {
          setPendingFormAction(null);
        }}
        onConfirm={handleConfirmDiscardForm}
      />
    </section>
  );
}
