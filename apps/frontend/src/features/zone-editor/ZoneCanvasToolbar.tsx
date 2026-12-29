import {
  CheckSquare,
  Eye,
  EyeOff,
  Hand,
  Minus,
  Plus,
  Redo2,
  RefreshCw,
  Trash2,
  Undo2,
} from "lucide-react";
import { memo } from "react";
import type { ZoneEditorMode } from "./ZoneCanvas";

export interface ZoneCanvasToolbarProps {
  mode: ZoneEditorMode;
  canUndo: boolean;
  canRedo: boolean;
  draftPointCount: number;
  draftClosed: boolean;
  drawingDisabled: boolean;
  zoom: number;
  minZoom: number;
  maxZoom: number;
  activePanMode: boolean;
  showLabels: boolean;
  snapshotLoading: boolean;
  onUndo: () => void;
  onRedo: () => void;
  onClearDraft: () => void;
  onCloseDraft: () => void;
  onZoomIn: () => void;
  onZoomOut: () => void;
  onResetZoom: () => void;
  onTogglePanMode: () => void;
  onToggleLabels: () => void;
  onReloadSnapshot: () => void;
}

export const ZoneCanvasToolbar = memo(function ZoneCanvasToolbar({
  mode,
  canUndo,
  canRedo,
  draftPointCount,
  draftClosed,
  drawingDisabled,
  zoom,
  minZoom,
  maxZoom,
  activePanMode,
  showLabels,
  snapshotLoading,
  onUndo,
  onRedo,
  onClearDraft,
  onCloseDraft,
  onZoomIn,
  onZoomOut,
  onResetZoom,
  onTogglePanMode,
  onToggleLabels,
  onReloadSnapshot,
}: ZoneCanvasToolbarProps) {
  return (
    <div className="zone-canvas__toolbar">
      <div className="zone-canvas__controls">
        <span className="zone-canvas__mode-pill" data-mode={mode}>
          {mode === "edit" ? "Đang sửa" : "Vẽ mới"}
        </span>

        <div
          className="zone-canvas__segmented"
          role="group"
          aria-label="Lịch sử chỉnh sửa"
        >
          <button
            type="button"
            className="zone-canvas__seg-btn"
            onClick={onUndo}
            disabled={!canUndo}
            aria-label="Hoàn tác"
            title="Hoàn tác (Ctrl+Z)"
          >
            <Undo2 size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="zone-canvas__seg-btn"
            onClick={onRedo}
            disabled={!canRedo}
            aria-label="Làm lại"
            title="Làm lại (Ctrl+Shift+Z / Ctrl+Y)"
          >
            <Redo2 size={14} aria-hidden="true" />
          </button>
        </div>

        {mode === "draw" ? (
          <>
            <button
              type="button"
              className="btn btn--sm zone-canvas__tool-btn"
              onClick={onClearDraft}
              disabled={draftPointCount === 0}
            >
              <Trash2 size={13} aria-hidden="true" />
              <span>Xóa nháp</span>
            </button>
            <button
              type="button"
              className="btn btn--sm btn--primary zone-canvas__tool-btn"
              onClick={onCloseDraft}
              disabled={draftClosed || draftPointCount < 3 || drawingDisabled}
            >
              <CheckSquare size={13} aria-hidden="true" />
              <span>Khép kín vùng</span>
            </button>
          </>
        ) : null}
      </div>

      <div className="zone-canvas__controls">
        <div
          className="zone-canvas__segmented zone-canvas__zoom-group"
          role="group"
          aria-label="Thu phóng ảnh"
        >
          <button
            type="button"
            className="zone-canvas__seg-btn"
            aria-label="Thu nhỏ ảnh"
            title="Thu nhỏ ảnh"
            onClick={onZoomOut}
            disabled={zoom <= minZoom}
          >
            <Minus size={13} aria-hidden="true" />
          </button>
          <span
            className="zone-canvas__zoom-value tabular-nums"
            aria-live="polite"
          >
            {Math.round(zoom * 100)}%
          </span>
          <button
            type="button"
            className="zone-canvas__seg-btn"
            aria-label="Phóng to ảnh"
            title="Phóng to ảnh"
            onClick={onZoomIn}
            disabled={zoom >= maxZoom}
          >
            <Plus size={13} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="zone-canvas__seg-btn zone-canvas__seg-btn--text"
            onClick={onResetZoom}
            disabled={zoom <= minZoom}
          >
            Vừa khung
          </button>
        </div>

        {zoom > minZoom ? (
          <button
            type="button"
            className={`btn btn--sm zone-canvas__tool-btn${activePanMode ? " btn--primary" : ""}`}
            aria-pressed={activePanMode}
            onClick={onTogglePanMode}
          >
            <Hand size={13} aria-hidden="true" />
            <span>Kéo ảnh</span>
          </button>
        ) : null}

        <button
          type="button"
          className="btn btn--sm zone-canvas__tool-btn"
          aria-pressed={!showLabels}
          onClick={onToggleLabels}
        >
          {showLabels ? (
            <EyeOff size={13} aria-hidden="true" />
          ) : (
            <Eye size={13} aria-hidden="true" />
          )}
          <span>{showLabels ? "Ẩn nhãn" : "Hiện nhãn"}</span>
        </button>

        <button
          type="button"
          className="btn btn--sm zone-canvas__tool-btn"
          aria-label={snapshotLoading ? "Đang tải ảnh…" : "Tải lại ảnh"}
          title="Tải lại ảnh"
          onClick={onReloadSnapshot}
          disabled={snapshotLoading}
        >
          <RefreshCw size={13} aria-hidden="true" />
          <span>{snapshotLoading ? "Đang tải…" : "Tải lại"}</span>
        </button>
      </div>
    </div>
  );
});
