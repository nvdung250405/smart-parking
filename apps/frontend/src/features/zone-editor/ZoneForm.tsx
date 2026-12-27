import {
  AlertTriangle,
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  ChevronRight,
  Copy,
  Plus,
  Shrink,
  X,
} from "lucide-react";
import { memo, useEffect, useState, type FormEvent } from "react";
import type {
  NormalizedPoint,
  ZoneCreateRequest,
  ZoneResponse,
  ZoneType,
  ZoneUpdateRequest,
} from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { FieldError } from "../../components/FieldError";
import {
  roundNormalized,
  validateNormalizedPolygon,
} from "../../lib/geometry";
import type { ZoneEditorMode } from "./ZoneCanvas";

export interface ZoneFormProps {
  mode: ZoneEditorMode;
  selectedZone: ZoneResponse | null;
  label: string;
  zoneType: ZoneType;
  thresholdSec: string;
  polygon: readonly NormalizedPoint[];
  saving: boolean;
  deleting: boolean;
  createDisabled?: boolean;
  duplicateDisabled?: boolean;
  overlappingSlotLabels?: readonly string[] | undefined;
  submitError: string | null;
  fieldErrors: Readonly<Record<string, string>>;
  onLabelChange: (value: string) => void;
  onZoneTypeChange: (value: ZoneType) => void;
  onThresholdChange: (value: string) => void;
  onUpdateVertex: (index: number, point: NormalizedPoint) => void;
  onNudgeWholePolygon: (dx: number, dy: number) => void;
  onInsetPolygon?: (() => void) | undefined;
  onRemoveVertex: (index: number) => void;
  onAddVertex: () => void;
  onDuplicateZone: () => void;
  onResetSelection: () => void;
  onCreate: (payload: ZoneCreateRequest) => Promise<void>;
  onUpdate: (zoneId: string, payload: ZoneUpdateRequest) => Promise<void>;
  onDelete: (zoneId: string) => Promise<void>;
}

const NUDGE_STEP = 0.01;
const WHOLE_MOVE_STEPS = [0.005, 0.01, 0.02] as const;

export const ZoneForm = memo(function ZoneForm({
  mode,
  selectedZone,
  label,
  zoneType,
  thresholdSec,
  polygon,
  saving,
  deleting,
  createDisabled = false,
  duplicateDisabled = false,
  overlappingSlotLabels,
  submitError,
  fieldErrors,
  onLabelChange,
  onZoneTypeChange,
  onThresholdChange,
  onUpdateVertex,
  onNudgeWholePolygon,
  onInsetPolygon,
  onRemoveVertex,
  onAddVertex,
  onDuplicateZone,
  onResetSelection,
  onCreate,
  onUpdate,
  onDelete,
}: ZoneFormProps) {
  const [localErrors, setLocalErrors] = useState<Record<string, string>>({});
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [wholeMoveStep, setWholeMoveStep] = useState<number>(0.01);
  const [coordsOpen, setCoordsOpen] = useState(false);

  const selectedZoneId = selectedZone?.zone_id ?? null;

  useEffect(() => {
    setLocalErrors({});
  }, [selectedZoneId, mode]);

  useEffect(() => {
    setLocalErrors((prev) => {
      if (!prev.label) {
        return prev;
      }
      const copy = { ...prev };
      delete copy.label;
      return copy;
    });
  }, [label]);

  useEffect(() => {
    setLocalErrors((prev) => {
      if (!prev.violation_threshold_sec) {
        return prev;
      }
      const copy = { ...prev };
      delete copy.violation_threshold_sec;
      return copy;
    });
  }, [thresholdSec]);

  useEffect(() => {
    setLocalErrors((prev) => {
      if (!prev.polygon) {
        return prev;
      }
      const copy = { ...prev };
      delete copy.polygon;
      return copy;
    });
  }, [polygon]);

  const mergedError = (field: string): string | undefined =>
    localErrors[field] ?? fieldErrors[field];

  const labelError = mergedError("label");
  const thresholdError = mergedError("violation_threshold_sec");
  const polygonError = mergedError("polygon");

  useEffect(() => {
    if (polygonError) {
      setCoordsOpen(true);
    }
  }, [polygonError]);

  const handleSubmit = async (
    event: FormEvent<HTMLFormElement>,
  ): Promise<void> => {
    event.preventDefault();
    const nextErrors: Record<string, string> = {};
    const trimmedLabel = label.trim();

    if (!trimmedLabel) {
      nextErrors.label = "Vui lòng nhập tên vùng.";
    }

    let parsedThreshold: number | null = null;
    if (zoneType === "NO_PARKING") {
      const value = Number(thresholdSec);
      if (
        thresholdSec.trim() === "" ||
        !Number.isFinite(value) ||
        !Number.isInteger(value) ||
        value < 5
      ) {
        nextErrors.violation_threshold_sec =
          "Ngưỡng cảnh báo phải là số nguyên >= 5 giây.";
      } else {
        parsedThreshold = value;
      }
    }

    const polyResult = validateNormalizedPolygon(polygon);
    if (!polyResult.valid) {
      nextErrors.polygon = polyResult.reason ?? "Khung vùng không hợp lệ.";
    }

    setLocalErrors(nextErrors);
    if (Object.keys(nextErrors).length > 0) {
      return;
    }

    const normalizedPolygon = polygon.map(
      (pt): NormalizedPoint => [roundNormalized(pt[0]), roundNormalized(pt[1])],
    );

    if (mode === "edit" && selectedZone) {
      await onUpdate(selectedZone.zone_id, {
        label: trimmedLabel,
        polygon: normalizedPolygon,
        violation_threshold_sec:
          selectedZone.zone_type === "NO_PARKING" ? parsedThreshold : null,
      });
      return;
    }

    await onCreate({
      label: trimmedLabel,
      zone_type: zoneType,
      polygon: normalizedPolygon,
      violation_threshold_sec:
        zoneType === "NO_PARKING" ? parsedThreshold : null,
    });
  };

  const handleCoordInput = (
    index: number,
    axis: 0 | 1,
    rawValue: string,
  ): void => {
    if (rawValue.trim() === "") {
      return;
    }
    const current = polygon[index];
    if (!current) {
      return;
    }
    const parsed = Number(rawValue);
    if (!Number.isFinite(parsed)) {
      return;
    }
    const clamped = roundNormalized(parsed);
    const nextPoint: NormalizedPoint =
      axis === 0 ? [clamped, current[1]] : [current[0], clamped];
    onUpdateVertex(index, nextPoint);
  };

  const handleNudge = (index: number, dx: number, dy: number): void => {
    const current = polygon[index];
    if (!current) {
      return;
    }
    onUpdateVertex(index, [
      roundNormalized(current[0] + dx),
      roundNormalized(current[1] + dy),
    ]);
  };

  const busy = saving || deleting;

  return (
    <section className="card card--compact">
      <form
        className="zone-form"
        noValidate
        onSubmit={(event) => {
          void handleSubmit(event);
        }}
      >
        <div className="zone-form__header">
          <h2 className="zone-form__title">
            {mode === "edit" && selectedZone
              ? `Chỉnh sửa vùng: ${selectedZone.label}`
              : "Tạo vùng mới"}
          </h2>
          <span className="zone-form__mode-chip" data-mode={mode}>
            {mode === "edit" ? "Đang sửa" : "Vẽ mới"}
          </span>
        </div>

        {submitError ? (
          <div className="alert-banner alert-banner--error" role="alert">
            <AlertTriangle size={16} aria-hidden="true" />
            <span>{submitError}</span>
          </div>
        ) : null}

        <div className="zone-form__row-2col">
          <div className="field-group">
            <label htmlFor="zone-label-input" className="field-label">
              Tên vùng
            </label>
            <input
              id="zone-label-input"
              type="text"
              className="field-input"
              value={label}
              onChange={(event) => {
                onLabelChange(event.target.value);
                if (localErrors.label) {
                  setLocalErrors((prev) => {
                    const copy = { ...prev };
                    delete copy.label;
                    return copy;
                  });
                }
              }}
              placeholder={zoneType === "NO_PARKING" ? "VD: NP-01" : "VD: A-01"}
              aria-invalid={labelError ? "true" : undefined}
              aria-describedby={labelError ? "zone-label-error" : undefined}
              disabled={busy}
            />
            <FieldError id="zone-label-error" message={labelError} />
          </div>

          <div className="field-group">
            <label htmlFor="zone-type-select" className="field-label">
              Loại vùng
            </label>
            <select
              id="zone-type-select"
              className="field-select"
              value={zoneType}
              title={
                mode === "edit"
                  ? "Không thể đổi loại vùng sau khi đã tạo."
                  : undefined
              }
              onChange={(event) => {
                onZoneTypeChange(event.target.value as ZoneType);
              }}
              disabled={mode === "edit" || busy}
            >
              <option value="PARKING_SLOT">Ô đỗ xe</option>
              <option value="NO_PARKING">Vùng cấm đỗ</option>
            </select>
          </div>
        </div>

        {zoneType === "NO_PARKING" ? (
          <div className="field-group">
            <label htmlFor="zone-threshold-input" className="field-label">
              Thời gian đỗ tối đa (giây)
            </label>
            <input
              id="zone-threshold-input"
              type="number"
              min={5}
              step={1}
              className="field-input"
              value={thresholdSec}
              placeholder="60"
              onChange={(event) => {
                onThresholdChange(event.target.value);
              }}
              aria-invalid={thresholdError ? "true" : undefined}
              aria-describedby={
                thresholdError ? "zone-threshold-error" : "zone-threshold-hint"
              }
              disabled={busy}
            />
            <span id="zone-threshold-hint" className="field-hint">
              Quá thời gian này hệ thống sẽ báo vi phạm (tối thiểu 5 giây).
            </span>
            <FieldError id="zone-threshold-error" message={thresholdError} />
          </div>
        ) : null}

        <div className="zone-form__coords">
          <details
            className="zone-form__details"
            open={coordsOpen}
            onToggle={(event) => {
              setCoordsOpen(event.currentTarget.open);
            }}
          >
            <summary className="zone-form__details-summary">
              <span className="zone-form__details-title">
                <ChevronRight
                  size={15}
                  className="zone-form__details-chevron"
                  aria-hidden="true"
                />
                <span>Tinh chỉnh tọa độ chính xác (bàn phím)</span>
              </span>
              <span className="zone-form__details-count mono tabular-nums">
                {polygon.length} đỉnh
              </span>
            </summary>

            <div className="zone-form__details-body">
              <div className="zone-form__coords-header">
                <span className="field-hint">
                  Tọa độ tỷ lệ (0–1 theo khung ảnh) ({polygon.length} đỉnh)
                </span>
                <button
                  type="button"
                  className="btn btn--sm"
                  onClick={onAddVertex}
                  disabled={busy || createDisabled}
                >
                  <Plus size={14} aria-hidden="true" />
                  <span>Thêm đỉnh</span>
                </button>
              </div>

              {polygon.length >= 3 ? (
                <div
                  className="zone-form__whole-move"
                  role="group"
                  aria-label="Di chuyển cả vùng"
                >
                  <div className="zone-form__whole-move-header">
                    <span className="field-label">Di chuyển cả vùng</span>
                    <label className="zone-form__step-label">
                      <span>Bước</span>
                      <select
                        aria-label="Bước dịch chuyển cả vùng"
                        className="zone-form__step-select"
                        value={String(wholeMoveStep)}
                        onChange={(event) => {
                          const parsed = Number(event.target.value);
                          if (Number.isFinite(parsed) && parsed > 0) {
                            setWholeMoveStep(parsed);
                          }
                        }}
                        disabled={busy}
                      >
                        {WHOLE_MOVE_STEPS.map((step) => (
                          <option key={step} value={String(step)}>
                            {step}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                  <div className="zone-form__nudge-group">
                    <button
                      type="button"
                      className="zone-form__nudge-btn"
                      aria-label="Dịch cả vùng sang trái"
                      onClick={() => {
                        onNudgeWholePolygon(-wholeMoveStep, 0);
                      }}
                      disabled={busy}
                    >
                      <ArrowLeft size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="zone-form__nudge-btn"
                      aria-label="Dịch cả vùng sang phải"
                      onClick={() => {
                        onNudgeWholePolygon(wholeMoveStep, 0);
                      }}
                      disabled={busy}
                    >
                      <ArrowRight size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="zone-form__nudge-btn"
                      aria-label="Dịch cả vùng lên trên"
                      onClick={() => {
                        onNudgeWholePolygon(0, -wholeMoveStep);
                      }}
                      disabled={busy}
                    >
                      <ArrowUp size={14} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="zone-form__nudge-btn"
                      aria-label="Dịch cả vùng xuống dưới"
                      onClick={() => {
                        onNudgeWholePolygon(0, wholeMoveStep);
                      }}
                      disabled={busy}
                    >
                      <ArrowDown size={14} aria-hidden="true" />
                    </button>
                  </div>
                </div>
              ) : null}

              {polygon.length === 0 ? (
                <p className="field-hint zone-form__empty-hint">
                  Chưa có đỉnh nào. Nhấp lên ảnh tham chiếu hoặc nhấn &quot;Thêm
                  đỉnh&quot;.
                </p>
              ) : (
                <div className="data-table-wrap">
                  <table className="zone-form__coords-table">
                    <thead>
                      <tr>
                        <th scope="col">#</th>
                        <th scope="col">x</th>
                        <th scope="col">y</th>
                        <th scope="col">Vi chỉnh</th>
                        <th scope="col" aria-label="Xóa đỉnh" />
                      </tr>
                    </thead>
                    <tbody>
                      {polygon.map((pt, index) => (
                        <tr key={index}>
                          <td className="mono tabular-nums">{index + 1}</td>
                          <td>
                            <input
                              type="number"
                              className="zone-form__coord-input"
                              aria-label={`Đỉnh ${index + 1} tọa độ x`}
                              min={0}
                              max={1}
                              step={0.005}
                              value={pt[0]}
                              onChange={(event) => {
                                handleCoordInput(index, 0, event.target.value);
                              }}
                              disabled={busy}
                            />
                          </td>
                          <td>
                            <input
                              type="number"
                              className="zone-form__coord-input"
                              aria-label={`Đỉnh ${index + 1} tọa độ y`}
                              min={0}
                              max={1}
                              step={0.005}
                              value={pt[1]}
                              onChange={(event) => {
                                handleCoordInput(index, 1, event.target.value);
                              }}
                              disabled={busy}
                            />
                          </td>
                          <td>
                            <div className="zone-form__nudge-group">
                              <button
                                type="button"
                                className="zone-form__nudge-btn"
                                aria-label={`Dịch đỉnh ${index + 1} sang trái`}
                                onClick={() => {
                                  handleNudge(index, -NUDGE_STEP, 0);
                                }}
                                disabled={busy}
                              >
                                <ArrowLeft size={13} aria-hidden="true" />
                              </button>
                              <button
                                type="button"
                                className="zone-form__nudge-btn"
                                aria-label={`Dịch đỉnh ${index + 1} sang phải`}
                                onClick={() => {
                                  handleNudge(index, NUDGE_STEP, 0);
                                }}
                                disabled={busy}
                              >
                                <ArrowRight size={13} aria-hidden="true" />
                              </button>
                              <button
                                type="button"
                                className="zone-form__nudge-btn"
                                aria-label={`Dịch đỉnh ${index + 1} lên trên`}
                                onClick={() => {
                                  handleNudge(index, 0, -NUDGE_STEP);
                                }}
                                disabled={busy}
                              >
                                <ArrowUp size={13} aria-hidden="true" />
                              </button>
                              <button
                                type="button"
                                className="zone-form__nudge-btn"
                                aria-label={`Dịch đỉnh ${index + 1} xuống dưới`}
                                onClick={() => {
                                  handleNudge(index, 0, NUDGE_STEP);
                                }}
                                disabled={busy}
                              >
                                <ArrowDown size={13} aria-hidden="true" />
                              </button>
                            </div>
                          </td>
                          <td>
                            <button
                              type="button"
                              className="zone-form__nudge-btn"
                              aria-label={`Xóa đỉnh ${index + 1}`}
                              onClick={() => {
                                onRemoveVertex(index);
                              }}
                              disabled={busy || polygon.length <= 3}
                            >
                              <X size={13} aria-hidden="true" />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </details>

          <FieldError id="zone-polygon-error" message={polygonError} />
        </div>

        {zoneType === "PARKING_SLOT" &&
        overlappingSlotLabels &&
        overlappingSlotLabels.length > 0 ? (
          <div
            className="alert-banner alert-banner--warning zone-form__overlap-warning"
            role="status"
          >
            <AlertTriangle
              size={16}
              className="zone-form__overlap-icon"
              aria-hidden="true"
            />
            <span>
              Khung vùng đang chạm hoặc đè lên ô đỗ:{" "}
              <strong>{overlappingSlotLabels.join(", ")}</strong>. Nên bấm
              &quot;Thu gọn viền (-6%)&quot; để chừa khe đệm tránh báo nhầm.
            </span>
          </div>
        ) : null}

        {onInsetPolygon ? (
          <div className="zone-form__quick-tools">
            <button
              type="button"
              className="btn btn--sm zone-form__inset-btn"
              onClick={onInsetPolygon}
              disabled={busy || polygon.length < 3}
              title="Co nhẹ khung vùng vào trong 6% để tạo khe đệm giữa các ô kề nhau, tránh báo nhầm khi xe đỗ sát vạch."
            >
              <Shrink size={14} aria-hidden="true" />
              <span>Thu gọn viền (-6%)</span>
            </button>
          </div>
        ) : null}

        {createDisabled ? (
          <p className="field-hint zone-form__empty-hint" role="status">
            Camera cần đang trực tuyến và có ảnh xem trước mới có thể tạo vùng
            mới.
          </p>
        ) : null}

        <div className="zone-form__actions">
          <div className="zone-form__actions-primary">
            <button
              type="submit"
              className="btn btn--primary zone-form__save-btn"
              disabled={busy || createDisabled}
            >
              {saving ? "Đang lưu…" : "Lưu vùng"}
            </button>
            <button
              type="button"
              className="btn"
              onClick={onResetSelection}
              disabled={busy}
            >
              Hủy chọn
            </button>
          </div>

          {mode === "edit" && selectedZone ? (
            <div className="zone-form__actions-secondary">
              <button
                type="button"
                className="btn btn--sm"
                onClick={onDuplicateZone}
                disabled={busy || duplicateDisabled}
              >
                <Copy size={14} aria-hidden="true" />
                <span>Nhân bản vùng</span>
              </button>
              <button
                type="button"
                className="btn btn--sm zone-form__delete-btn"
                onClick={() => {
                  setConfirmDeleteOpen(true);
                }}
                disabled={busy}
              >
                Xóa vùng
              </button>
            </div>
          ) : null}
        </div>
      </form>

      <ConfirmDialog
        open={confirmDeleteOpen}
        title="Xác nhận xóa vùng"
        message={
          selectedZone
            ? `Bạn có chắc muốn xóa vùng "${selectedZone.label}"? Lịch sử vi phạm trước đây của vùng này vẫn được bảo toàn.`
            : ""
        }
        subject={selectedZone?.label}
        confirmLabel="Xóa vùng"
        cancelLabel="Hủy"
        danger
        busy={deleting}
        onCancel={() => {
          setConfirmDeleteOpen(false);
        }}
        onConfirm={() => {
          if (!selectedZone) {
            return;
          }
          void onDelete(selectedZone.zone_id).then(() => {
            setConfirmDeleteOpen(false);
          });
        }}
      />
    </section>
  );
});
