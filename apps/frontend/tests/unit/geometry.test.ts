import { describe, expect, it } from "vitest";
import {
  computeContainedMediaRect,
  duplicatePolygonOffset,
  normalizedToPixel,
  pixelToNormalized,
  translatePolygonClamped,
  validateNormalizedPolygon,
} from "../../src/lib/geometry";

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

describe("translatePolygonClamped", () => {
  it("returns empty array for empty polygon", () => {
    expect(translatePolygonClamped([], 0.1, 0.1)).toEqual([]);
  });

  it("shifts all vertices uniformly when inside bounds", () => {
    const moved = translatePolygonClamped(
      [
        [0.1, 0.2],
        [0.3, 0.2],
        [0.3, 0.5],
        [0.1, 0.5],
      ],
      0.05,
      -0.05,
    );
    expect(moved).toEqual([
      [0.15, 0.15],
      [0.35, 0.15],
      [0.35, 0.45],
      [0.15, 0.45],
    ]);
  });

  it("clamps at right and bottom edges while preserving exact width and height", () => {
    const poly = [
      [0.7, 0.6],
      [0.9, 0.6],
      [0.9, 0.85],
      [0.7, 0.85],
    ] as const;
    const moved = translatePolygonClamped(poly, 0.25, 0.3);
    expect(moved).toEqual([
      [0.8, 0.75],
      [1, 0.75],
      [1, 1],
      [0.8, 1],
    ]);
    const p0 = moved[0];
    const p1 = moved[1];
    const p2 = moved[2];
    expect(p0).toBeDefined();
    expect(p1).toBeDefined();
    expect(p2).toBeDefined();
    if (p0 && p1 && p2) {
      expect(p1[0] - p0[0]).toBeCloseTo(0.2, 4);
      expect(p2[1] - p1[1]).toBeCloseTo(0.25, 4);
    }
  });

  it("clamps at left and top edges while preserving exact width and height", () => {
    const poly = [
      [0.05, 0.1],
      [0.25, 0.1],
      [0.25, 0.4],
      [0.05, 0.4],
    ] as const;
    const moved = translatePolygonClamped(poly, -0.2, -0.3);
    expect(moved).toEqual([
      [0, 0],
      [0.2, 0],
      [0.2, 0.3],
      [0, 0.3],
    ]);
  });
});

describe("duplicatePolygonOffset", () => {
  it("returns empty array for empty polygon", () => {
    expect(duplicatePolygonOffset([])).toEqual([]);
  });

  it("applies default positive offset when space is available", () => {
    const duplicated = duplicatePolygonOffset([
      [0.1, 0.2],
      [0.3, 0.2],
      [0.3, 0.4],
      [0.1, 0.4],
    ]);
    expect(duplicated).toEqual([
      [0.13, 0.23],
      [0.33, 0.23],
      [0.33, 0.43],
      [0.13, 0.43],
    ]);
  });

  it("falls back to negative offset when stuck at bottom-right corner", () => {
    const duplicated = duplicatePolygonOffset([
      [0.8, 0.8],
      [1, 0.8],
      [1, 1],
      [0.8, 1],
    ]);
    expect(duplicated).toEqual([
      [0.77, 0.77],
      [0.97, 0.77],
      [0.97, 0.97],
      [0.77, 0.97],
    ]);
  });
});
