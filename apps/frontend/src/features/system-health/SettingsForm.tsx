import { AlertCircle } from "lucide-react";
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import {
  getSystemSettings,
  isApiError,
  mapFieldErrors,
  updateSystemSettings,
} from "../../api/client";
import type {
  SystemSettingsResponse,
  SystemSettingsUpdateRequest,
} from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { FieldError } from "../../components/FieldError";
import { StatePanel } from "../../components/StatePanel";
import { StatusBadge } from "../../components/StatusBadge";
import { useToast } from "../../components/ToastProvider";
import { isAbortError } from "../../lib/errors";
import { formatLocalTime } from "../../lib/format";

export interface SettingsFormProps {
  onSaved?: ((settings: SystemSettingsResponse) => void) | undefined;
  onDirtyChange?: ((dirty: boolean) => void) | undefined;
}

interface SettingsDraft {
  ttl_days: string;
  debounce_occupied_sec: string;
  debounce_empty_sec: string;
  grace_period_sec: string;
  default_violation_threshold_sec: string;
  camera_offline_timeout_sec: string;
  bottom_band_ratio: string;
  snapshot_quota_mb: string;
  worker_max_fps: string;
  lan_readonly_enabled: boolean;
}

const WORKER_MAX_FPS_PRESETS = [
  { label: "Tự động", value: "" },
  { label: "Tiết kiệm (1.0)", value: "1" },
  { label: "Cân bằng (1.5)", value: "1.5" },
  { label: "Mượt (2.5)", value: "2.5" },
  { label: "Không giới hạn", value: "0" },
] as const;

function toDraft(settings: SystemSettingsResponse): SettingsDraft {
  return {
    ttl_days: String(settings.ttl_days),
    debounce_occupied_sec: String(settings.debounce_occupied_sec),
    debounce_empty_sec: String(settings.debounce_empty_sec),
    grace_period_sec: String(settings.grace_period_sec),
    default_violation_threshold_sec: String(
      settings.default_violation_threshold_sec,
    ),
    camera_offline_timeout_sec: String(settings.camera_offline_timeout_sec),
    bottom_band_ratio: String(settings.bottom_band_ratio),
    snapshot_quota_mb: String(settings.snapshot_quota_mb),
    worker_max_fps:
      settings.worker_max_fps === null ? "" : String(settings.worker_max_fps),
    lan_readonly_enabled: settings.lan_readonly_enabled,
  };
}

function parseStrictNumber(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed) {
    return null;
  }
  const value = Number(trimmed);
  if (!Number.isFinite(value)) {
    return null;
  }
  return value;
}

function validateSettingsDraft(draft: SettingsDraft): {
  errors: Record<string, string>;
  payload: SystemSettingsUpdateRequest | null;
} {
  const errors: Record<string, string> = {};

  const ttlDays = parseStrictNumber(draft.ttl_days);
  if (
    ttlDays === null ||
    !Number.isInteger(ttlDays) ||
    ttlDays < 7 ||
    ttlDays > 30
  ) {
    errors.ttl_days = "Thời gian lưu ảnh phải là số nguyên từ 7 đến 30 ngày.";
  }

  const debounceOccupied = parseStrictNumber(draft.debounce_occupied_sec);
  if (
    debounceOccupied === null ||
    !Number.isInteger(debounceOccupied) ||
    debounceOccupied < 1
  ) {
    errors.debounce_occupied_sec = "Giá trị phải là số nguyên lớn hơn hoặc bằng 1 giây.";
  }

  const debounceEmpty = parseStrictNumber(draft.debounce_empty_sec);
  if (
    debounceEmpty === null ||
    !Number.isInteger(debounceEmpty) ||
    debounceEmpty < 1
  ) {
    errors.debounce_empty_sec = "Giá trị phải là số nguyên lớn hơn hoặc bằng 1 giây.";
  }

  const gracePeriod = parseStrictNumber(draft.grace_period_sec);
  if (
    gracePeriod === null ||
    !Number.isInteger(gracePeriod) ||
    gracePeriod < 0
  ) {
    errors.grace_period_sec = "Giá trị phải là số nguyên lớn hơn hoặc bằng 0 giây.";
  }

  const defaultViolation = parseStrictNumber(
    draft.default_violation_threshold_sec,
  );
  if (
    defaultViolation === null ||
    !Number.isInteger(defaultViolation) ||
    defaultViolation < 5
  ) {
    errors.default_violation_threshold_sec =
      "Ngưỡng vi phạm mặc định phải là số nguyên lớn hơn hoặc bằng 5 giây.";
  }

  const offlineTimeout = parseStrictNumber(draft.camera_offline_timeout_sec);
  if (
    offlineTimeout === null ||
    !Number.isInteger(offlineTimeout) ||
    offlineTimeout < 5
  ) {
    errors.camera_offline_timeout_sec =
      "Thời gian chờ mất tín hiệu phải là số nguyên lớn hơn hoặc bằng 5 giây.";
  }

  const bottomBand = parseStrictNumber(draft.bottom_band_ratio);
  if (bottomBand === null || bottomBand <= 0 || bottomBand > 1) {
    errors.bottom_band_ratio = "Tỷ lệ phải nằm trong khoảng (0, 1].";
  }

  const quotaMb = parseStrictNumber(draft.snapshot_quota_mb);
  if (quotaMb === null || !Number.isInteger(quotaMb) || quotaMb < 50) {
    errors.snapshot_quota_mb =
      "Hạn mức dung lượng ảnh phải là số nguyên lớn hơn hoặc bằng 50 MB.";
  }

  const trimmedMaxFps = draft.worker_max_fps.trim();
  let workerMaxFps: number | null = null;
  if (trimmedMaxFps !== "") {
    const parsedMaxFps = parseStrictNumber(trimmedMaxFps);
    if (
      parsedMaxFps === null ||
      !(parsedMaxFps === 0 || (parsedMaxFps >= 0.5 && parsedMaxFps <= 30))
    ) {
      errors.worker_max_fps =
        "Để trống (Tự động), nhập 0 (Không giới hạn) hoặc số từ 0.5 đến 30 khung/giây.";
    } else {
      workerMaxFps = parsedMaxFps === 0 ? 0 : parsedMaxFps;
    }
  }

  if (Object.keys(errors).length > 0) {
    return { errors, payload: null };
  }

  return {
    errors,
    payload: {
      ttl_days: ttlDays as number,
      debounce_occupied_sec: debounceOccupied as number,
      debounce_empty_sec: debounceEmpty as number,
      grace_period_sec: gracePeriod as number,
      default_violation_threshold_sec: defaultViolation as number,
      camera_offline_timeout_sec: offlineTimeout as number,
      bottom_band_ratio: bottomBand as number,
      snapshot_quota_mb: quotaMb as number,
      worker_max_fps: workerMaxFps,
      lan_readonly_enabled: draft.lan_readonly_enabled,
    },
  };
}

function isDraftDirty(
  draft: SettingsDraft | null,
  saved: SystemSettingsResponse | null,
): boolean {
  if (!draft || !saved) {
    return false;
  }
  const baseline = toDraft(saved);
  return (
    draft.ttl_days !== baseline.ttl_days ||
    draft.debounce_occupied_sec !== baseline.debounce_occupied_sec ||
    draft.debounce_empty_sec !== baseline.debounce_empty_sec ||
    draft.grace_period_sec !== baseline.grace_period_sec ||
    draft.default_violation_threshold_sec !==
      baseline.default_violation_threshold_sec ||
    draft.camera_offline_timeout_sec !==
      baseline.camera_offline_timeout_sec ||
    draft.bottom_band_ratio !== baseline.bottom_band_ratio ||
    draft.snapshot_quota_mb !== baseline.snapshot_quota_mb ||
    draft.worker_max_fps !== baseline.worker_max_fps ||
    draft.lan_readonly_enabled !== baseline.lan_readonly_enabled
  );
}

export function SettingsForm({ onSaved, onDirtyChange }: SettingsFormProps) {
  const { showToast, hasProvider: hasToastProvider } = useToast();
  const [savedSettings, setSavedSettings] =
    useState<SystemSettingsResponse | null>(null);
  const [draft, setDraft] = useState<SettingsDraft | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [confirmResetOpen, setConfirmResetOpen] = useState(false);

  const loadAbortRef = useRef<AbortController | null>(null);
  const saveAbortRef = useRef<AbortController | null>(null);

  const loadSettings = useCallback(() => {
    loadAbortRef.current?.abort();
    const controller = new AbortController();
    loadAbortRef.current = controller;

    setLoading(true);
    setLoadError(null);

    void getSystemSettings(controller.signal)
      .then((response) => {
        if (controller.signal.aborted) {
          return;
        }
        setSavedSettings(response);
        setDraft(toDraft(response));
        setFieldErrors({});
        setFormError(null);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || isAbortError(error)) {
          return;
        }
        setLoadError(
          isApiError(error)
            ? error.message
            : "Không thể tải cấu hình hệ thống.",
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });
  }, []);

  useEffect(() => {
    loadSettings();
    return () => {
      loadAbortRef.current?.abort();
      saveAbortRef.current?.abort();
    };
  }, [loadSettings]);

  const handleSubmit = async (
    event: FormEvent<HTMLFormElement>,
  ): Promise<void> => {
    event.preventDefault();
    if (!draft) {
      return;
    }

    setSuccessMessage(null);
    const { errors, payload } = validateSettingsDraft(draft);
    if (!payload) {
      setFieldErrors(errors);
      setFormError(
        "Cấu hình chưa hợp lệ. Các giá trị đã lưu trước đó vẫn được giữ nguyên.",
      );
      return;
    }

    saveAbortRef.current?.abort();
    const controller = new AbortController();
    saveAbortRef.current = controller;

    setSaving(true);
    setFieldErrors({});
    setFormError(null);

    try {
      const updated = await updateSystemSettings(payload, controller.signal);
      if (controller.signal.aborted) {
        return;
      }
      setSavedSettings(updated);
      setDraft(toDraft(updated));
      const message = `Đã lưu cấu hình thành công (bản #${updated.config_version}).`;
      setSuccessMessage(message);
      showToast({ tone: "success", message });
      onSaved?.(updated);
    } catch (error: unknown) {
      if (controller.signal.aborted || isAbortError(error)) {
        return;
      }
      if (isApiError(error)) {
        setFieldErrors(mapFieldErrors(error));
        setFormError(error.message);
      } else {
        setFormError("Không thể cập nhật cấu hình hệ thống. Vui lòng thử lại.");
      }
    } finally {
      if (!controller.signal.aborted) {
        setSaving(false);
      }
    }
  };

  const updateDraftField = <K extends keyof SettingsDraft>(
    field: K,
    value: SettingsDraft[K],
  ): void => {
    setDraft((prev) => (prev ? { ...prev, [field]: value } : prev));
    setSuccessMessage(null);
    setFieldErrors((prev) => {
      if (!prev[field]) {
        return prev;
      }
      const next = { ...prev };
      delete next[field];
      return next;
    });
  };

  const handleReset = (): void => {
    if (!savedSettings) {
      return;
    }
    setDraft(toDraft(savedSettings));
    setFieldErrors({});
    setFormError(null);
    setSuccessMessage(null);
  };

  const isDirty = isDraftDirty(draft, savedSettings);

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  return (
    <section className="card" aria-label="Cấu hình hệ thống">
      <div className="section-header">
        <div>
          <h2 className="section-header__title">Cấu hình hệ thống</h2>
          <p
            className="section-header__subtitle"
            title={
              savedSettings
                ? `config_version: ${savedSettings.config_version}`
                : undefined
            }
          >
            {savedSettings
              ? `Đang áp dụng bản cấu hình #${savedSettings.config_version} · Cập nhật lúc ${formatLocalTime(savedSettings.updated_at)}`
              : "Thiết lập thời gian nhận diện, tốc độ xử lý, lưu trữ ảnh và chia sẻ mạng nội bộ."}
          </p>
        </div>
      </div>

      {loading ? (
        <StatePanel
          variant="loading"
          title="Đang tải cấu hình hệ thống…"
          description="Vui lòng chờ trong giây lát."
        />
      ) : null}

      {!loading && loadError ? (
        <StatePanel
          variant="error"
          title="Không thể tải cấu hình"
          description={loadError}
          action={
            <button
              type="button"
              className="btn btn--primary"
              onClick={loadSettings}
            >
              Thử lại
            </button>
          }
        />
      ) : null}

      {!loading && !loadError && draft ? (
        <form
          onSubmit={(event) => {
            void handleSubmit(event);
          }}
          noValidate
        >
          {formError ? (
            <div
              className="alert-banner alert-banner--error alert-banner--spaced-bottom"
              role="alert"
            >
              {formError}
            </div>
          ) : null}

          {successMessage && !hasToastProvider ? (
            <div
              className="alert-banner alert-banner--success alert-banner--spaced-bottom"
              role="status"
            >
              {successMessage}
            </div>
          ) : null}

          <div className="settings-sections">
            <fieldset className="settings-section">
              <legend className="settings-section__legend">
                Nhận diện &amp; Cảnh báo vi phạm
              </legend>
              <div className="settings-grid">
                <div className="field-group">
                  <label
                    className="field-label"
                    htmlFor="setting-debounce-occupied"
                  >
                    Thời gian xác nhận xe đã đỗ (giây)
                  </label>
                  <input
                    id="setting-debounce-occupied"
                    name="debounce_occupied_sec"
                    type="number"
                    step="1"
                    className="field-input tabular-nums"
                    value={draft.debounce_occupied_sec}
                    aria-invalid={Boolean(fieldErrors.debounce_occupied_sec)}
                    aria-describedby={
                      fieldErrors.debounce_occupied_sec
                        ? "setting-debounce-occupied-error setting-debounce-occupied-hint"
                        : "setting-debounce-occupied-hint"
                    }
                    onChange={(event) => {
                      updateDraftField(
                        "debounce_occupied_sec",
                        event.target.value,
                      );
                    }}
                  />
                  <span
                    id="setting-debounce-occupied-hint"
                    className="field-hint"
                  >
                    Xe đứng ổn định tối thiểu chừng này giây mới tính là đã đỗ
                    (từ 1 giây).
                  </span>
                  <FieldError
                    id="setting-debounce-occupied-error"
                    message={fieldErrors.debounce_occupied_sec}
                  />
                </div>

                <div className="field-group">
                  <label
                    className="field-label"
                    htmlFor="setting-debounce-empty"
                  >
                    Thời gian xác nhận ô đã trống (giây)
                  </label>
                  <input
                    id="setting-debounce-empty"
                    name="debounce_empty_sec"
                    type="number"
                    step="1"
                    className="field-input tabular-nums"
                    value={draft.debounce_empty_sec}
                    aria-invalid={Boolean(fieldErrors.debounce_empty_sec)}
                    aria-describedby={
                      fieldErrors.debounce_empty_sec
                        ? "setting-debounce-empty-error setting-debounce-empty-hint"
                        : "setting-debounce-empty-hint"
                    }
                    onChange={(event) => {
                      updateDraftField("debounce_empty_sec", event.target.value);
                    }}
                  />
                  <span id="setting-debounce-empty-hint" className="field-hint">
                    Ô trống ổn định tối thiểu chừng này giây mới chuyển sang
                    trống (từ 1 giây).
                  </span>
                  <FieldError
                    id="setting-debounce-empty-error"
                    message={fieldErrors.debounce_empty_sec}
                  />
                </div>

                <div className="field-group">
                  <label
                    className="field-label"
                    htmlFor="setting-default-violation-threshold"
                  >
                    Thời gian đỗ tối đa mặc định ở vùng cấm (giây)
                  </label>
                  <input
                    id="setting-default-violation-threshold"
                    name="default_violation_threshold_sec"
                    type="number"
                    step="1"
                    className="field-input tabular-nums"
                    value={draft.default_violation_threshold_sec}
                    aria-invalid={Boolean(
                      fieldErrors.default_violation_threshold_sec,
                    )}
                    aria-describedby={
                      fieldErrors.default_violation_threshold_sec
                        ? "setting-default-violation-threshold-error setting-default-violation-threshold-hint"
                        : "setting-default-violation-threshold-hint"
                    }
                    onChange={(event) => {
                      updateDraftField(
                        "default_violation_threshold_sec",
                        event.target.value,
                      );
                    }}
                  />
                  <span
                    id="setting-default-violation-threshold-hint"
                    className="field-hint"
                  >
                    Áp dụng cho vùng cấm chưa đặt mức riêng (tối thiểu 5 giây).
                  </span>
                  <FieldError
                    id="setting-default-violation-threshold-error"
                    message={fieldErrors.default_violation_threshold_sec}
                  />
                </div>

                <div className="field-group">
                  <label
                    className="field-label"
                    htmlFor="setting-grace-period"
                  >
                    Thời gian giữ đếm khi xe bị khuất (giây)
                  </label>
                  <input
                    id="setting-grace-period"
                    name="grace_period_sec"
                    type="number"
                    step="1"
                    className="field-input tabular-nums"
                    value={draft.grace_period_sec}
                    aria-invalid={Boolean(fieldErrors.grace_period_sec)}
                    aria-describedby={
                      fieldErrors.grace_period_sec
                        ? "setting-grace-period-error setting-grace-period-hint"
                        : "setting-grace-period-hint"
                    }
                    onChange={(event) => {
                      updateDraftField("grace_period_sec", event.target.value);
                    }}
                  />
                  <span id="setting-grace-period-hint" className="field-hint">
                    Xe tạm bị che khuất trong khoảng này sẽ không bị đếm lại từ
                    đầu (từ 0 giây).
                  </span>
                  <FieldError
                    id="setting-grace-period-error"
                    message={fieldErrors.grace_period_sec}
                  />
                </div>

                <div className="field-group">
                  <label
                    className="field-label"
                    htmlFor="setting-camera-offline-timeout"
                  >
                    Thời gian chờ trước khi báo mất tín hiệu (giây)
                  </label>
                  <input
                    id="setting-camera-offline-timeout"
                    name="camera_offline_timeout_sec"
                    type="number"
                    step="1"
                    className="field-input tabular-nums"
                    value={draft.camera_offline_timeout_sec}
                    aria-invalid={Boolean(
                      fieldErrors.camera_offline_timeout_sec,
                    )}
                    aria-describedby={
                      fieldErrors.camera_offline_timeout_sec
                        ? "setting-camera-offline-timeout-error setting-camera-offline-timeout-hint"
                        : "setting-camera-offline-timeout-hint"
                    }
                    onChange={(event) => {
                      updateDraftField(
                        "camera_offline_timeout_sec",
                        event.target.value,
                      );
                    }}
                  />
                  <span
                    id="setting-camera-offline-timeout-hint"
                    className="field-hint"
                  >
                    Quá thời gian này không có khung hình mới sẽ báo mất kết nối
                    (tối thiểu 5 giây).
                  </span>
                  <FieldError
                    id="setting-camera-offline-timeout-error"
                    message={fieldErrors.camera_offline_timeout_sec}
                  />
                </div>

                <div className="field-group">
                  <label
                    className="field-label"
                    htmlFor="setting-bottom-band"
                    title="Tỷ lệ phần đáy xe nằm trong ô (bottom_band_ratio)"
                  >
                    Độ phủ tối thiểu để tính có xe
                  </label>
                  <input
                    id="setting-bottom-band"
                    name="bottom_band_ratio"
                    type="number"
                    step="0.05"
                    className="field-input tabular-nums"
                    value={draft.bottom_band_ratio}
                    aria-invalid={Boolean(fieldErrors.bottom_band_ratio)}
                    aria-describedby={
                      fieldErrors.bottom_band_ratio
                        ? "setting-bottom-band-error setting-bottom-band-hint"
                        : "setting-bottom-band-hint"
                    }
                    onChange={(event) => {
                      updateDraftField("bottom_band_ratio", event.target.value);
                    }}
                  />
                  <span id="setting-bottom-band-hint" className="field-hint">
                    Tỷ lệ phần đáy xe nằm trong ô, từ 0.01 đến 1 (mặc định
                    0.25).
                  </span>
                  <FieldError
                    id="setting-bottom-band-error"
                    message={fieldErrors.bottom_band_ratio}
                  />
                </div>
              </div>
            </fieldset>

            <fieldset className="settings-section">
              <legend className="settings-section__legend">
                Tốc độ xử lý AI
              </legend>
              <div className="field-group">
                <label className="field-label" htmlFor="setting-worker-max-fps">
                  Giới hạn tốc độ xử lý mỗi camera (khung/giây)
                </label>
                <input
                  id="setting-worker-max-fps"
                  name="worker_max_fps"
                  type="number"
                  min="0"
                  max="30"
                  step="0.5"
                  placeholder="Tự động (1.5 trên CPU / tối đa trên GPU)"
                  className="field-input tabular-nums"
                  value={draft.worker_max_fps}
                  aria-invalid={Boolean(fieldErrors.worker_max_fps)}
                  aria-describedby={
                    fieldErrors.worker_max_fps
                      ? "setting-worker-max-fps-error setting-worker-max-fps-hint"
                      : "setting-worker-max-fps-hint"
                  }
                  onChange={(event) => {
                    updateDraftField("worker_max_fps", event.target.value);
                  }}
                />
                <div
                  className="settings-fps-presets"
                  role="group"
                  aria-label="Chọn nhanh tốc độ xử lý"
                >
                  {WORKER_MAX_FPS_PRESETS.map((preset) => {
                    const isSelected =
                      preset.value === ""
                        ? draft.worker_max_fps.trim() === ""
                        : parseStrictNumber(draft.worker_max_fps) ===
                          Number(preset.value);
                    return (
                      <button
                        key={preset.label}
                        type="button"
                        className="settings-preset-chip"
                        aria-pressed={isSelected}
                        disabled={saving}
                        onClick={() => {
                          updateDraftField("worker_max_fps", preset.value);
                        }}
                      >
                        {preset.label}
                      </button>
                    );
                  })}
                </div>
                <span id="setting-worker-max-fps-hint" className="field-hint">
                  Để trống = Tự động (1.5 khung/giây trên CPU, không giới hạn
                  trên GPU); nhập 0 = Không giới hạn; hoặc nhập từ 0.5 đến 30.
                  Áp dụng ngay không cần khởi động lại.
                </span>
                <FieldError
                  id="setting-worker-max-fps-error"
                  message={fieldErrors.worker_max_fps}
                />
              </div>
            </fieldset>

            <fieldset className="settings-section">
              <legend className="settings-section__legend">
                Lưu trữ ảnh bằng chứng &amp; Quyền riêng tư
              </legend>
              <div className="settings-grid">
                <div className="field-group">
                  <label
                    className="field-label"
                    htmlFor="setting-ttl-days"
                    title="Tự động xóa ảnh quá hạn (TTL)"
                  >
                    Thời gian lưu ảnh bằng chứng (ngày)
                  </label>
                  <input
                    id="setting-ttl-days"
                    name="ttl_days"
                    type="number"
                    step="1"
                    className="field-input tabular-nums"
                    value={draft.ttl_days}
                    aria-invalid={Boolean(fieldErrors.ttl_days)}
                    aria-describedby={
                      fieldErrors.ttl_days
                        ? "setting-ttl-days-error setting-ttl-days-hint"
                        : "setting-ttl-days-hint"
                    }
                    onChange={(event) => {
                      updateDraftField("ttl_days", event.target.value);
                    }}
                  />
                  <span id="setting-ttl-days-hint" className="field-hint">
                    Số nguyên từ 7 đến 30 ngày; ảnh quá hạn sẽ tự động xóa.
                  </span>
                  <FieldError
                    id="setting-ttl-days-error"
                    message={fieldErrors.ttl_days}
                  />
                </div>

                <div className="field-group">
                  <label
                    className="field-label"
                    htmlFor="setting-snapshot-quota"
                  >
                    Hạn mức dung lượng ảnh (MB)
                  </label>
                  <input
                    id="setting-snapshot-quota"
                    name="snapshot_quota_mb"
                    type="number"
                    step="1"
                    className="field-input tabular-nums"
                    value={draft.snapshot_quota_mb}
                    aria-invalid={Boolean(fieldErrors.snapshot_quota_mb)}
                    aria-describedby={
                      fieldErrors.snapshot_quota_mb
                        ? "setting-snapshot-quota-error setting-snapshot-quota-hint"
                        : "setting-snapshot-quota-hint"
                    }
                    onChange={(event) => {
                      updateDraftField("snapshot_quota_mb", event.target.value);
                    }}
                  />
                  <span
                    id="setting-snapshot-quota-hint"
                    className="field-hint"
                    title="Cơ chế xoay vòng FIFO"
                  >
                    Tối thiểu 50 MB (tự động xóa ảnh cũ nhất trước khi đầy).
                  </span>
                  <FieldError
                    id="setting-snapshot-quota-error"
                    message={fieldErrors.snapshot_quota_mb}
                  />
                </div>
              </div>
            </fieldset>

            <fieldset className="settings-section">
              <legend className="settings-section__legend">
                Chia sẻ trong mạng nội bộ (LAN)
              </legend>
              <div className="settings-lan-box">
                <label className="checkbox-row">
                  <input
                    id="setting-lan-readonly"
                    name="lan_readonly_enabled"
                    type="checkbox"
                    checked={draft.lan_readonly_enabled}
                    aria-invalid={Boolean(fieldErrors.lan_readonly_enabled)}
                    aria-describedby={
                      fieldErrors.lan_readonly_enabled
                        ? "setting-lan-readonly-error setting-lan-readonly-hint"
                        : "setting-lan-readonly-hint"
                    }
                    onChange={(event) => {
                      updateDraftField(
                        "lan_readonly_enabled",
                        event.target.checked,
                      );
                    }}
                  />
                  <span>
                    Cho phép các máy khác trong mạng nội bộ xem số chỗ trống
                  </span>
                </label>
                <span id="setting-lan-readonly-hint" className="field-hint">
                  Khi bật, thiết bị khác trong mạng LAN chỉ có thể xem trạng
                  thái bãi xe, không thể thay đổi cài đặt hay xử lý vi phạm.
                </span>
                <FieldError
                  id="setting-lan-readonly-error"
                  message={fieldErrors.lan_readonly_enabled}
                />
              </div>
            </fieldset>
          </div>

          <div className="settings-form__footer">
            <div className="settings-form__status">
              <span className="field-hint">
                {savedSettings
                  ? `Cấu hình hiện tại: #${savedSettings.config_version}.`
                  : ""}
              </span>
              {isDirty ? (
                <StatusBadge
                  tone="violation"
                  icon={<AlertCircle size={14} aria-hidden="true" />}
                  label="Có thay đổi chưa lưu"
                />
              ) : null}
            </div>
            <div className="settings-form__actions">
              <button
                type="button"
                className="btn"
                disabled={saving || !isDirty}
                onClick={() => {
                  setConfirmResetOpen(true);
                }}
              >
                Khôi phục đã lưu
              </button>
              <button
                type="submit"
                className="btn btn--primary"
                disabled={saving}
              >
                {saving ? "Đang lưu…" : "Lưu cấu hình"}
              </button>
            </div>
          </div>
        </form>
      ) : null}

      <ConfirmDialog
        open={confirmResetOpen}
        title="Khôi phục cấu hình đã lưu?"
        message="Mọi thay đổi cấu hình bạn vừa chỉnh sửa sẽ bị hủy bỏ và quay về phiên bản đã lưu gần nhất."
        subject={
          savedSettings ? `Cấu hình #${savedSettings.config_version}` : undefined
        }
        confirmLabel="Khôi phục"
        cancelLabel="Giữ thay đổi"
        danger
        onCancel={() => {
          setConfirmResetOpen(false);
        }}
        onConfirm={() => {
          handleReset();
          setConfirmResetOpen(false);
          showToast({
            tone: "info",
            message: "Đã khôi phục cấu hình đã lưu.",
          });
        }}
      />
    </section>
  );
}
