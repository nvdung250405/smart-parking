import { useCallback, useState } from "react";
import type { NormalizedPoint } from "../api/types";
import { roundNormalized } from "../lib/geometry";

interface PolygonHistoryState {
  past: NormalizedPoint[][];
  present: NormalizedPoint[];
  future: NormalizedPoint[][];
}

function clonePolygon(polygon: readonly NormalizedPoint[]): NormalizedPoint[] {
  return polygon.map((pt): NormalizedPoint => [pt[0], pt[1]]);
}

export function arePolygonsEqual(
  a: readonly NormalizedPoint[],
  b: readonly NormalizedPoint[],
): boolean {
  if (a.length !== b.length) {
    return false;
  }
  for (let i = 0; i < a.length; i += 1) {
    const pa = a[i];
    const pb = b[i];
    if (!pa || !pb) {
      return false;
    }
    if (
      Math.abs(roundNormalized(pa[0]) - roundNormalized(pb[0])) > 1e-6 ||
      Math.abs(roundNormalized(pa[1]) - roundNormalized(pb[1])) > 1e-6
    ) {
      return false;
    }
  }
  return true;
}

export interface UsePolygonHistoryResult {
  present: NormalizedPoint[];
  canUndo: boolean;
  canRedo: boolean;
  push: (
    nextOrUpdater:
      | readonly NormalizedPoint[]
      | ((prev: readonly NormalizedPoint[]) => readonly NormalizedPoint[]),
  ) => void;
  replaceWithoutHistory: (next: readonly NormalizedPoint[]) => void;
  commitSnapshot: (
    before: readonly NormalizedPoint[],
    after: readonly NormalizedPoint[],
  ) => void;
  undo: () => void;
  redo: () => void;
  reset: (next: readonly NormalizedPoint[]) => void;
}

export function usePolygonHistory(
  initial: readonly NormalizedPoint[] = [],
  maxDepth = 20,
): UsePolygonHistoryResult {
  const [state, setState] = useState<PolygonHistoryState>(() => ({
    past: [],
    present: clonePolygon(initial),
    future: [],
  }));

  const push = useCallback(
    (
      nextOrUpdater:
        | readonly NormalizedPoint[]
        | ((prev: readonly NormalizedPoint[]) => readonly NormalizedPoint[]),
    ) => {
      setState((prev) => {
        const rawNext =
          typeof nextOrUpdater === "function"
            ? nextOrUpdater(prev.present)
            : nextOrUpdater;
        if (arePolygonsEqual(prev.present, rawNext)) {
          return prev;
        }
        const nextPast = [...prev.past, clonePolygon(prev.present)];
        if (nextPast.length > maxDepth) {
          nextPast.splice(0, nextPast.length - maxDepth);
        }
        return {
          past: nextPast,
          present: clonePolygon(rawNext),
          future: [],
        };
      });
    },
    [maxDepth],
  );

  const replaceWithoutHistory = useCallback(
    (next: readonly NormalizedPoint[]) => {
      setState((prev) => ({
        ...prev,
        present: clonePolygon(next),
      }));
    },
    [],
  );

  const commitSnapshot = useCallback(
    (
      before: readonly NormalizedPoint[],
      after: readonly NormalizedPoint[],
    ) => {
      setState((prev) => {
        if (arePolygonsEqual(before, after)) {
          return prev;
        }
        const nextPast = [...prev.past, clonePolygon(before)];
        if (nextPast.length > maxDepth) {
          nextPast.splice(0, nextPast.length - maxDepth);
        }
        return {
          past: nextPast,
          present: clonePolygon(after),
          future: [],
        };
      });
    },
    [maxDepth],
  );

  const undo = useCallback((): void => {
    setState((prev) => {
      if (prev.past.length === 0) {
        return prev;
      }
      const previous = prev.past[prev.past.length - 1];
      if (!previous) {
        return prev;
      }
      const nextFuture = [clonePolygon(prev.present), ...prev.future];
      if (nextFuture.length > maxDepth) {
        nextFuture.length = maxDepth;
      }
      return {
        past: prev.past.slice(0, -1),
        present: clonePolygon(previous),
        future: nextFuture,
      };
    });
  }, [maxDepth]);

  const redo = useCallback((): void => {
    setState((prev) => {
      if (prev.future.length === 0) {
        return prev;
      }
      const next = prev.future[0];
      if (!next) {
        return prev;
      }
      const nextPast = [...prev.past, clonePolygon(prev.present)];
      if (nextPast.length > maxDepth) {
        nextPast.splice(0, nextPast.length - maxDepth);
      }
      return {
        past: nextPast,
        present: clonePolygon(next),
        future: prev.future.slice(1),
      };
    });
  }, [maxDepth]);

  const reset = useCallback((next: readonly NormalizedPoint[]) => {
    setState({
      past: [],
      present: clonePolygon(next),
      future: [],
    });
  }, []);

  return {
    present: state.present,
    canUndo: state.past.length > 0,
    canRedo: state.future.length > 0,
    push,
    replaceWithoutHistory,
    commitSnapshot,
    undo,
    redo,
    reset,
  };
}
