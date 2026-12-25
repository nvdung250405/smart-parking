import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  computeContainedMediaRect,
  type PixelRect,
  type Size2D,
} from "../lib/geometry";

const DEFAULT_CONTAINER_SIZE: Size2D = { width: 640, height: 360 };
const ZERO_SIZE: Size2D = { width: 0, height: 0 };

export interface UseContainedMediaRectResult {
  frameRef: React.RefObject<HTMLDivElement | null>;
  containerSize: Size2D;
  naturalSize: Size2D;
  mediaRect: PixelRect;
  setNaturalSize: React.Dispatch<React.SetStateAction<Size2D>>;
  resetNaturalSize: () => void;
  updateNaturalSizeFromImage: (img: HTMLImageElement) => void;
}

export function useContainedMediaRect(): UseContainedMediaRectResult {
  const frameRef = useRef<HTMLDivElement | null>(null);
  const [containerSize, setContainerSize] = useState<Size2D>(
    DEFAULT_CONTAINER_SIZE,
  );
  const [naturalSize, setNaturalSize] = useState<Size2D>(ZERO_SIZE);

  useEffect(() => {
    const frameEl = frameRef.current;
    if (!frameEl) {
      return;
    }

    const updateSize = (): void => {
      const { width, height } = frameEl.getBoundingClientRect();
      if (width > 0 && height > 0) {
        setContainerSize((prev) =>
          prev.width === width && prev.height === height
            ? prev
            : { width, height },
        );
      }
    };

    updateSize();

    if (typeof ResizeObserver === "function") {
      const observer = new ResizeObserver((entries) => {
        const entry = entries[0];
        if (!entry) {
          return;
        }
        const { width, height } = entry.contentRect;
        if (width > 0 && height > 0) {
          setContainerSize((prev) =>
            prev.width === width && prev.height === height
              ? prev
              : { width, height },
          );
        }
      });
      observer.observe(frameEl);
      return () => {
        observer.disconnect();
      };
    }

    window.addEventListener("resize", updateSize);
    return () => {
      window.removeEventListener("resize", updateSize);
    };
  }, []);

  const resetNaturalSize = useCallback(() => {
    setNaturalSize(ZERO_SIZE);
  }, []);

  const updateNaturalSizeFromImage = useCallback((img: HTMLImageElement) => {
    if (img.naturalWidth > 0 && img.naturalHeight > 0) {
      setNaturalSize({
        width: img.naturalWidth,
        height: img.naturalHeight,
      });
    }
  }, []);

  const mediaRect = useMemo(
    () => computeContainedMediaRect(containerSize, naturalSize),
    [containerSize, naturalSize],
  );

  return {
    frameRef,
    containerSize,
    naturalSize,
    mediaRect,
    setNaturalSize,
    resetNaturalSize,
    updateNaturalSizeFromImage,
  };
}
