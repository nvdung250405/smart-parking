import { describe, expect, it } from "vitest";
import {
  computeContainedMediaRect,
  normalizedToPixel,
  pixelToNormalized,
  validateNormalizedPolygon,
} from "../../../lib/geometry";

describe("geometry helpers", () => {
  it("computes pillarboxed rect when natural image is narrower than container", () => {
    const rect = computeContainedMediaRect(
      { width: 800, height: 400 },
      { width: 400, height: 400 },
    );
    expect(rect).toEqual({ x: 200, y: 0, width: 400, height: 400 });
  });

  it("computes letterboxed rect when natural image is wider than container", () => {
    const rect = computeContainedMediaRect(
      { width: 640, height: 480 },
      { width: 1280, height: 480 },
    );
    expect(rect).toEqual({ x: 0, y: 120, width: 640, height: 240 });
  });

  it("falls back to full container when natural size is unknown", () => {
    const rect = computeContainedMediaRect(
      { width: 640, height: 360 },
      { width: 0, height: 0 },
    );
    expect(rect).toEqual({ x: 0, y: 0, width: 640, height: 360 });
  });

  it("converts normalized <-> pixel bidirectionally under letterboxing", () => {
    const rect = computeContainedMediaRect(
      { width: 800, height: 600 },
      { width: 1600, height: 900 },
    );
    const point = [0.25, 0.75] as const;
    const pixel = normalizedToPixel(point, rect);
    expect(pixel.x).toBeCloseTo(200, 4);
    expect(pixel.y).toBeCloseTo(rect.y + 0.75 * rect.height, 4);

    const roundTrip = pixelToNormalized(pixel.x, pixel.y, rect);
    expect(roundTrip[0]).toBeCloseTo(0.25, 4);
    expect(roundTrip[1]).toBeCloseTo(0.75, 4);
  });

  it("clamps out-of-bounds pixels in letterbox bars to [0, 1]", () => {
    const rect = { x: 100, y: 50, width: 400, height: 200 };
    expect(pixelToNormalized(10, 10, rect)).toEqual([0, 0]);
    expect(pixelToNormalized(600, 400, rect)).toEqual([1, 1]);
  });
});

describe("validateNormalizedPolygon", () => {
  it("accepts a valid convex quad", () => {
    const result = validateNormalizedPolygon([
      [0.1, 0.1],
      [0.4, 0.1],
      [0.4, 0.4],
      [0.1, 0.4],
    ]);
    expect(result).toEqual({ valid: true, reason: null });
  });

  it("accepts a valid concave L-shaped polygon", () => {
    const result = validateNormalizedPolygon([
      [0.1, 0.1],
      [0.5, 0.1],
      [0.5, 0.3],
      [0.3, 0.3],
      [0.3, 0.6],
      [0.1, 0.6],
    ]);
    expect(result).toEqual({ valid: true, reason: null });
  });

  it("rejects fewer than 3 vertices", () => {
    const result = validateNormalizedPolygon([
      [0.1, 0.1],
      [0.4, 0.4],
    ]);
    expect(result.valid).toBe(false);
  });

  it("rejects duplicate adjacent vertices", () => {
    const result = validateNormalizedPolygon([
      [0.1, 0.1],
      [0.1, 0.1],
      [0.4, 0.1],
      [0.4, 0.4],
    ]);
    expect(result.valid).toBe(false);
  });

  it("rejects collinear zero-area polygon", () => {
    const result = validateNormalizedPolygon([
      [0.1, 0.1],
      [0.3, 0.3],
      [0.6, 0.6],
    ]);
    expect(result.valid).toBe(false);
  });

  it("rejects self-intersecting bowtie polygon", () => {
    const result = validateNormalizedPolygon([
      [0.1, 0.1],
      [0.5, 0.5],
      [0.5, 0.1],
      [0.1, 0.5],
    ]);
    expect(result.valid).toBe(false);
  });

  it("rejects coordinates outside [0, 1]", () => {
    const result = validateNormalizedPolygon([
      [-0.05, 0.1],
      [0.4, 0.1],
      [0.4, 0.4],
    ]);
    expect(result.valid).toBe(false);
  });
});
