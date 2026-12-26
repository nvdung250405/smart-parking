import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { usePolygonHistory } from "../../src/hooks/usePolygonHistory";

describe("usePolygonHistory", () => {
  it("supports push, undo, redo, and caps past history at maxDepth", () => {
    const { result } = renderHook(() => usePolygonHistory([], 3));

    expect(result.current.canUndo).toBe(false);
    expect(result.current.canRedo).toBe(false);

    act(() => {
      result.current.push([[0.1, 0.1]]);
      result.current.push([
        [0.1, 0.1],
        [0.2, 0.1],
      ]);
      result.current.push([
        [0.1, 0.1],
        [0.2, 0.1],
        [0.2, 0.2],
      ]);
      result.current.push([
        [0.1, 0.1],
        [0.2, 0.1],
        [0.2, 0.2],
        [0.1, 0.2],
      ]);
    });

    expect(result.current.present).toHaveLength(4);
    expect(result.current.canUndo).toBe(true);
    expect(result.current.canRedo).toBe(false);

    act(() => {
      result.current.undo();
    });
    expect(result.current.present).toHaveLength(3);
    expect(result.current.canRedo).toBe(true);

    act(() => {
      result.current.undo();
      result.current.undo();
    });
    expect(result.current.present).toHaveLength(1);
    expect(result.current.canUndo).toBe(false);

    act(() => {
      result.current.redo();
    });
    expect(result.current.present).toHaveLength(2);
  });

  it("commits a live drag as a single history step via replaceWithoutHistory and commitSnapshot", () => {
    const initial = [
      [0.1, 0.1],
      [0.3, 0.1],
      [0.3, 0.3],
    ] as const;
    const { result } = renderHook(() => usePolygonHistory(initial, 20));

    const mid = [
      [0.15, 0.15],
      [0.35, 0.15],
      [0.35, 0.35],
    ] as const;
    const finalPoly = [
      [0.2, 0.2],
      [0.4, 0.2],
      [0.4, 0.4],
    ] as const;

    act(() => {
      result.current.replaceWithoutHistory(mid);
      result.current.replaceWithoutHistory(finalPoly);
      result.current.commitSnapshot(initial, finalPoly);
    });

    expect(result.current.present).toEqual(finalPoly);
    expect(result.current.canUndo).toBe(true);

    act(() => {
      result.current.undo();
    });
    expect(result.current.present).toEqual(initial);
    expect(result.current.canUndo).toBe(false);
  });
});
