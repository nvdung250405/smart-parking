import { act, renderHook } from "@testing-library/react";
import type { RefObject } from "react";
import { describe, expect, it } from "vitest";
import {
  BUTTON_ZOOM_STEP,
  MAX_ZOOM,
  MIN_ZOOM,
  clampScroll,
  clampZoom,
  useCanvasViewport,
} from "../../src/features/zone-editor/useCanvasViewport";

const DEFAULT_SIZE = { width: 640, height: 360 };
const DEFAULT_MEDIA_RECT = { x: 0, y: 0, width: 640, height: 360 };

function createFrameRef(): RefObject<HTMLDivElement | null> {
  return { current: document.createElement("div") };
}

describe("useCanvasViewport", () => {
  it("clamps zoom to [MIN_ZOOM, MAX_ZOOM] in 0.05 steps and clamps scroll", () => {
    expect(clampZoom(0.2)).toBe(MIN_ZOOM);
    expect(clampZoom(9.9)).toBe(MAX_ZOOM);
    expect(clampZoom(1.23)).toBe(1.25);
    expect(clampZoom(2.02)).toBe(2);

    expect(clampScroll(-20, 100)).toBe(0);
    expect(clampScroll(50, 100)).toBe(50);
    expect(clampScroll(150, 100)).toBe(100);
    expect(clampScroll(10, -5)).toBe(0);
  });

  it("handles applyZoom, zoomIn, zoomOut, resetZoom, and resets panMode at 100%", () => {
    const frameRef = createFrameRef();
    const { result } = renderHook(() =>
      useCanvasViewport({
        cameraId: "cam-1",
        frameRef,
        containerSize: DEFAULT_SIZE,
        mediaRect: DEFAULT_MEDIA_RECT,
      }),
    );

    expect(result.current.zoom).toBe(MIN_ZOOM);
    expect(result.current.activePanMode).toBe(false);
    expect(result.current.effectivePanMode).toBe(false);

    // Toggling panMode at 100% does not activate pan mode until zoomed in.
    act(() => {
      result.current.zoomIn();
    });
    expect(result.current.zoom).toBe(MIN_ZOOM + BUTTON_ZOOM_STEP);

    act(() => {
      result.current.togglePanMode();
    });
    expect(result.current.activePanMode).toBe(true);
    expect(result.current.effectivePanMode).toBe(true);

    // Clamps to MAX_ZOOM on high applyZoom.
    act(() => {
      result.current.applyZoom(12);
    });
    expect(result.current.zoom).toBe(MAX_ZOOM);

    // Stepping down via zoomOut reduces by BUTTON_ZOOM_STEP.
    act(() => {
      result.current.zoomOut();
    });
    expect(result.current.zoom).toBe(MAX_ZOOM - BUTTON_ZOOM_STEP);

    // Returning to MIN_ZOOM clears panMode cleanly.
    act(() => {
      result.current.resetZoom();
    });
    expect(result.current.zoom).toBe(MIN_ZOOM);
    expect(result.current.activePanMode).toBe(false);
    expect(result.current.effectivePanMode).toBe(false);

    // Zooming in again after reset should NOT re-enable panMode.
    act(() => {
      result.current.zoomIn();
    });
    expect(result.current.activePanMode).toBe(false);
  });

  it("resets zoom to 100% when cameraId changes, but preserves zoom on same camera rerender", () => {
    const frameRef = createFrameRef();
    const { result, rerender } = renderHook(
      ({ cameraId }: { cameraId: string }) =>
        useCanvasViewport({
          cameraId,
          frameRef,
          containerSize: DEFAULT_SIZE,
          mediaRect: DEFAULT_MEDIA_RECT,
        }),
      { initialProps: { cameraId: "cam-1" } },
    );

    act(() => {
      result.current.applyZoom(2.5);
    });
    expect(result.current.zoom).toBe(2.5);

    // Rerendering with the same cameraId preserves zoom.
    rerender({ cameraId: "cam-1" });
    expect(result.current.zoom).toBe(2.5);

    // Switching to another camera resets zoom to MIN_ZOOM.
    rerender({ cameraId: "cam-2" });
    expect(result.current.zoom).toBe(MIN_ZOOM);
  });

  it("activates Space-pan only when zoom > 1 and clears on keyup or window blur", () => {
    const frameRef = createFrameRef();
    const { result } = renderHook(() =>
      useCanvasViewport({
        cameraId: "cam-1",
        frameRef,
        containerSize: DEFAULT_SIZE,
        mediaRect: DEFAULT_MEDIA_RECT,
      }),
    );

    // At 100% zoom, Space must NOT enable effectivePanMode.
    act(() => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", { code: "Space", key: " ", cancelable: true }),
      );
    });
    expect(result.current.effectivePanMode).toBe(false);

    // Zoom in, then Space enables effectivePanMode and prevents default scroll.
    act(() => {
      result.current.applyZoom(2);
    });
    const spaceDown = new KeyboardEvent("keydown", {
      code: "Space",
      key: " ",
      cancelable: true,
    });
    act(() => {
      window.dispatchEvent(spaceDown);
    });
    expect(spaceDown.defaultPrevented).toBe(true);
    expect(result.current.effectivePanMode).toBe(true);

    // Releasing Space disables Space-pan.
    act(() => {
      window.dispatchEvent(new KeyboardEvent("keyup", { code: "Space", key: " " }));
    });
    expect(result.current.effectivePanMode).toBe(false);

    // Holding Space then losing window focus clears Space-pan.
    act(() => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", { code: "Space", key: " ", cancelable: true }),
      );
    });
    expect(result.current.effectivePanMode).toBe(true);
    act(() => {
      window.dispatchEvent(new Event("blur"));
    });
    expect(result.current.effectivePanMode).toBe(false);

    // Space inside an INPUT element must be ignored.
    const input = document.createElement("input");
    document.body.appendChild(input);
    try {
      const inputSpace = new KeyboardEvent("keydown", {
        code: "Space",
        key: " ",
        bubbles: true,
        cancelable: true,
      });
      act(() => {
        input.dispatchEvent(inputSpace);
      });
      expect(inputSpace.defaultPrevented).toBe(false);
      expect(result.current.effectivePanMode).toBe(false);
    } finally {
      input.remove();
    }
  });
});
