import { act, renderHook } from "@testing-library/react";
import type { PointerEvent as ReactPointerEvent } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { NormalizedPoint } from "../../src/api/types";
import {
  useZoneDragAndPreview,
  type UseZoneDragAndPreviewOptions,
} from "../../src/features/zone-editor/useZoneDragAndPreview";

const SAMPLE_POLYGON: readonly NormalizedPoint[] = [
  [0.1, 0.1],
  [0.4, 0.1],
  [0.4, 0.4],
  [0.1, 0.4],
];

function makePolygonPointerEvent(
  clientX: number,
  clientY: number,
  overrides: Partial<{ pointerId: number; button: number }> = {},
): ReactPointerEvent<SVGPolygonElement> {
  const el = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
  return {
    pointerId: overrides.pointerId ?? 1,
    button: overrides.button ?? 0,
    clientX,
    clientY,
    currentTarget: el,
    stopPropagation: vi.fn(),
  } as unknown as ReactPointerEvent<SVGPolygonElement>;
}

function makeCirclePointerEvent(
  clientX: number,
  clientY: number,
  overrides: Partial<{ pointerId: number; button: number }> = {},
): ReactPointerEvent<SVGCircleElement> {
  const el = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  return {
    pointerId: overrides.pointerId ?? 1,
    button: overrides.button ?? 0,
    clientX,
    clientY,
    currentTarget: el,
    stopPropagation: vi.fn(),
  } as unknown as ReactPointerEvent<SVGCircleElement>;
}

function makeOptions(
  overrides: Partial<UseZoneDragAndPreviewOptions> = {},
): UseZoneDragAndPreviewOptions {
  return {
    cameraId: "cam-1",
    selectedZoneId: "zone-1",
    mode: "edit",
    draftPolygon: SAMPLE_POLYGON,
    draftClosed: true,
    effectivePanMode: false,
    canDragPolygon: true,
    clientToNormalized: (x: number, y: number): NormalizedPoint => [
      x / 1000,
      y / 1000,
    ],
    onCloseDraft: vi.fn(),
    onMoveVertex: vi.fn(),
    onPreviewVertex: vi.fn(),
    onPreviewPolygon: vi.fn(),
    onCommitPolygon: vi.fn(),
    onTranslatePolygon: vi.fn(),
    ...overrides,
  };
}

describe("useZoneDragAndPreview", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("coalesces multiple polygon pointer moves into one rAF preview and commits once on pointerUp", () => {
    let nextRafId = 1;
    const rafCallbacks = new Map<number, FrameRequestCallback>();
    const requestAnimationFrameMock = vi.fn((cb: FrameRequestCallback): number => {
      const id = nextRafId++;
      rafCallbacks.set(id, cb);
      return id;
    });
    const cancelAnimationFrameMock = vi.fn((id: number): void => {
      rafCallbacks.delete(id);
    });
    vi.stubGlobal("requestAnimationFrame", requestAnimationFrameMock);
    vi.stubGlobal("cancelAnimationFrame", cancelAnimationFrameMock);

    const onPreviewPolygon = vi.fn();
    const onCommitPolygon = vi.fn();
    const opts = makeOptions({ onPreviewPolygon, onCommitPolygon });
    const { result } = renderHook(() => useZoneDragAndPreview(opts));

    act(() => {
      result.current.handlePolygonPointerDown(makePolygonPointerEvent(100, 100));
    });
    expect(result.current.isDraggingPolygon).toBe(true);

    // Three moves within the same frame should schedule only 1 rAF callback.
    act(() => {
      result.current.handlePolygonPointerMove(makePolygonPointerEvent(150, 100));
      result.current.handlePolygonPointerMove(makePolygonPointerEvent(200, 150));
      result.current.handlePolygonPointerMove(makePolygonPointerEvent(250, 200));
    });
    expect(requestAnimationFrameMock).toHaveBeenCalledTimes(1);
    expect(onPreviewPolygon).not.toHaveBeenCalled();

    // Flush the animation frame: delivers only the latest translated polygon once.
    act(() => {
      const cb = rafCallbacks.get(1);
      expect(cb).toBeDefined();
      cb?.(16);
    });
    expect(onPreviewPolygon).toHaveBeenCalledTimes(1);
    const previewed = onPreviewPolygon.mock.calls[0]?.[0] as NormalizedPoint[];
    expect(previewed).toEqual([
      [0.25, 0.2],
      [0.55, 0.2],
      [0.55, 0.5],
      [0.25, 0.5],
    ]);

    // Queue one more move then release pointer before rAF fires: must flush and commit once.
    act(() => {
      result.current.handlePolygonPointerMove(makePolygonPointerEvent(300, 250));
    });
    expect(requestAnimationFrameMock).toHaveBeenCalledTimes(2);
    expect(onPreviewPolygon).toHaveBeenCalledTimes(1);

    act(() => {
      result.current.handlePolygonPointerUp(makePolygonPointerEvent(300, 250));
    });
    expect(cancelAnimationFrameMock).toHaveBeenCalledWith(2);
    expect(onPreviewPolygon).toHaveBeenCalledTimes(2);
    expect(onCommitPolygon).toHaveBeenCalledTimes(1);
    expect(onCommitPolygon).toHaveBeenCalledWith(SAMPLE_POLYGON, [
      [0.3, 0.25],
      [0.6, 0.25],
      [0.6, 0.55],
      [0.3, 0.55],
    ]);
    expect(result.current.isDraggingPolygon).toBe(false);
  });

  it("closes draft when clicking vertex 0 in draw mode with >= 3 points", () => {
    const onCloseDraft = vi.fn();
    const opts = makeOptions({
      mode: "draw",
      draftClosed: false,
      canDragPolygon: false,
      onCloseDraft,
    });
    const { result } = renderHook(() => useZoneDragAndPreview(opts));

    act(() => {
      result.current.handleVertexPointerDown(0, makeCirclePointerEvent(100, 100));
    });
    expect(onCloseDraft).toHaveBeenCalledTimes(1);
    expect(result.current.draggingIndex).toBeNull();
  });

  it("cancels pending rAF on unmount without leaking preview callbacks", () => {
    const rafCallbacks = new Map<number, FrameRequestCallback>();
    const requestAnimationFrameMock = vi.fn((cb: FrameRequestCallback): number => {
      rafCallbacks.set(42, cb);
      return 42;
    });
    const cancelAnimationFrameMock = vi.fn((id: number): void => {
      rafCallbacks.delete(id);
    });
    vi.stubGlobal("requestAnimationFrame", requestAnimationFrameMock);
    vi.stubGlobal("cancelAnimationFrame", cancelAnimationFrameMock);

    const onPreviewPolygon = vi.fn();
    const opts = makeOptions({ onPreviewPolygon });
    const { result, unmount } = renderHook(() => useZoneDragAndPreview(opts));

    act(() => {
      result.current.handlePolygonPointerDown(makePolygonPointerEvent(100, 100));
      result.current.handlePolygonPointerMove(makePolygonPointerEvent(200, 200));
    });
    expect(requestAnimationFrameMock).toHaveBeenCalledTimes(1);
    expect(onPreviewPolygon).not.toHaveBeenCalled();

    unmount();
    expect(cancelAnimationFrameMock).toHaveBeenCalledWith(42);
    expect(rafCallbacks.size).toBe(0);
    expect(onPreviewPolygon).not.toHaveBeenCalled();
  });

  it("cancels pending rAF and clears drag state when cameraId changes mid-drag", () => {
    const rafCallbacks = new Map<number, FrameRequestCallback>();
    const requestAnimationFrameMock = vi.fn((cb: FrameRequestCallback): number => {
      rafCallbacks.set(99, cb);
      return 99;
    });
    const cancelAnimationFrameMock = vi.fn((id: number): void => {
      rafCallbacks.delete(id);
    });
    vi.stubGlobal("requestAnimationFrame", requestAnimationFrameMock);
    vi.stubGlobal("cancelAnimationFrame", cancelAnimationFrameMock);

    const onPreviewPolygon = vi.fn();
    const onCommitPolygon = vi.fn();
    const { result, rerender } = renderHook(
      ({ cameraId }: { cameraId: string }) =>
        useZoneDragAndPreview(
          makeOptions({ cameraId, onPreviewPolygon, onCommitPolygon }),
        ),
      { initialProps: { cameraId: "cam-1" } },
    );

    act(() => {
      result.current.handlePolygonPointerDown(makePolygonPointerEvent(100, 100));
      result.current.handlePolygonPointerMove(makePolygonPointerEvent(250, 250));
    });
    expect(result.current.isDraggingPolygon).toBe(true);
    expect(requestAnimationFrameMock).toHaveBeenCalledTimes(1);

    // Switching cameras mid-drag cancels the queued rAF and clears drag state cleanly.
    rerender({ cameraId: "cam-2" });
    expect(cancelAnimationFrameMock).toHaveBeenCalledWith(99);
    expect(result.current.isDraggingPolygon).toBe(false);
    expect(result.current.draggingIndex).toBeNull();
    expect(onPreviewPolygon).not.toHaveBeenCalled();

    // Any stray pointerUp after camera change must NOT commit the abandoned drag.
    act(() => {
      result.current.handlePolygonPointerUp(makePolygonPointerEvent(250, 250));
    });
    expect(onCommitPolygon).not.toHaveBeenCalled();
  });
});
