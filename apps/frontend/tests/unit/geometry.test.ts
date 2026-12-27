import { describe, expect, it } from "vitest";
import type { ZoneResponse } from "../../src/api/types";
import {
  computeContainedMediaRect,
  doPolygonsOverlap,
  duplicatePolygonOffset,
  findOverlappingSlotLabels,
  insetPolygon,
  normalizedToPixel,
  pixelToNormalized,
  polygonArea,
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

describe("insetPolygon", () => {
  it("shrinks a quad uniformly toward its centroid while staying within [0, 1]", () => {
    const shrunk = insetPolygon(
      [
        [0.1, 0.2],
        [0.5, 0.2],
        [0.5, 0.6],
        [0.1, 0.6],
      ],
      0.06,
    );
    expect(shrunk).toEqual([
      [0.112, 0.212],
      [0.488, 0.212],
      [0.488, 0.588],
      [0.112, 0.588],
    ]);
    expect(validateNormalizedPolygon(shrunk)).toEqual({ valid: true, reason: null });
  });

  it("returns original copy when shrinking a tiny polygon would make it degenerate", () => {
    const tiny = [
      [0.5, 0.5],
      [0.5001, 0.5],
      [0.5, 0.5001],
    ] as const;
    const result = insetPolygon(tiny, 0.49);
    expect(result).toEqual([
      [0.5, 0.5],
      [0.5001, 0.5],
      [0.5, 0.5001],
    ]);
  });

  it("returns a copy unchanged when fewer than 3 vertices or ratio is out of bounds", () => {
    const twoPts = [
      [0.1, 0.1],
      [0.4, 0.4],
    ] as const;
    expect(insetPolygon(twoPts, 0.06)).toEqual([
      [0.1, 0.1],
      [0.4, 0.4],
    ]);

    const quad = [
      [0.1, 0.1],
      [0.4, 0.1],
      [0.4, 0.4],
      [0.1, 0.4],
    ] as const;
    expect(insetPolygon(quad, 0)).toEqual(quad);
    expect(insetPolygon(quad, -0.1)).toEqual(quad);
    expect(insetPolygon(quad, 0.5)).toEqual(quad);
  });
});

describe("doPolygonsOverlap", () => {
  const baseQuad = [
    [0.1, 0.1],
    [0.3, 0.1],
    [0.3, 0.3],
    [0.1, 0.3],
  ] as const;

  it("returns true for overlapping area, nested containment, shared edge, and shared vertex", () => {
    // Area overlap
    expect(
      doPolygonsOverlap(baseQuad, [
        [0.2, 0.2],
        [0.4, 0.2],
        [0.4, 0.4],
        [0.2, 0.4],
      ]),
    ).toBe(true);

    // Nested containment (inner inside outer)
    expect(
      doPolygonsOverlap(baseQuad, [
        [0.15, 0.15],
        [0.25, 0.15],
        [0.25, 0.25],
        [0.15, 0.25],
      ]),
    ).toBe(true);

    // Shared edge (touching along x = 0.3)
    expect(
      doPolygonsOverlap(baseQuad, [
        [0.3, 0.1],
        [0.5, 0.1],
        [0.5, 0.3],
        [0.3, 0.3],
      ]),
    ).toBe(true);

    // Shared single vertex (0.3, 0.3)
    expect(
      doPolygonsOverlap(baseQuad, [
        [0.3, 0.3],
        [0.5, 0.3],
        [0.5, 0.5],
        [0.3, 0.5],
      ]),
    ).toBe(true);
  });

  it("returns false for clearly separated polygons or invalid polygons", () => {
    expect(
      doPolygonsOverlap(baseQuad, [
        [0.32, 0.1],
        [0.52, 0.1],
        [0.52, 0.3],
        [0.32, 0.3],
      ]),
    ).toBe(false);
    expect(doPolygonsOverlap([[0.1, 0.1], [0.2, 0.2]], baseQuad)).toBe(false);
  });
});

describe("findOverlappingSlotLabels", () => {
  const zones: readonly Pick<
    ZoneResponse,
    "zone_id" | "label" | "zone_type" | "polygon"
  >[] = [
    {
      zone_id: "z-1",
      label: "A-02",
      zone_type: "PARKING_SLOT",
      polygon: [
        [0.1, 0.1],
        [0.3, 0.1],
        [0.3, 0.3],
        [0.1, 0.3],
      ],
    },
    {
      zone_id: "z-2",
      label: "A-01",
      zone_type: "PARKING_SLOT",
      polygon: [
        [0.3, 0.1],
        [0.5, 0.1],
        [0.5, 0.3],
        [0.3, 0.3],
      ],
    },
    {
      zone_id: "z-3",
      label: "NP-01",
      zone_type: "NO_PARKING",
      polygon: [
        [0.1, 0.1],
        [0.5, 0.1],
        [0.5, 0.4],
        [0.1, 0.4],
      ],
    },
  ];

  it("reports sorted overlapping PARKING_SLOT labels while excluding excludeZoneId and NO_PARKING", () => {
    const candidate = [
      [0.2, 0.15],
      [0.35, 0.15],
      [0.35, 0.25],
      [0.2, 0.25],
    ] as const;

    expect(findOverlappingSlotLabels(candidate, zones)).toEqual(["A-01", "A-02"]);
    expect(findOverlappingSlotLabels(candidate, zones, "z-2")).toEqual(["A-02"]);
    expect(findOverlappingSlotLabels([[0.1, 0.1], [0.2, 0.2]], zones)).toEqual([]);
  });
});

function createSeededRng(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function randomConvexPolygon(rng: () => number): [number, number][] {
  const cx = 0.15 + rng() * 0.7;
  const cy = 0.15 + rng() * 0.7;
  const maxR = Math.min(cx - 0.05, 0.95 - cx, cy - 0.05, 0.95 - cy);
  const radius = 0.05 + rng() * Math.max(0.01, maxR - 0.05);
  const count = 3 + Math.floor(rng() * 6);
  const baseAngle = rng() * Math.PI * 2;
  const step = (Math.PI * 2) / count;

  const vertices: [number, number][] = [];
  for (let i = 0; i < count; i += 1) {
    const jitter = (rng() - 0.5) * step * 0.4;
    const angle = baseAngle + i * step + jitter;
    const x = Math.round((cx + radius * Math.cos(angle)) * 10000) / 10000;
    const y = Math.round((cy + radius * Math.sin(angle)) * 10000) / 10000;
    vertices.push([
      Math.min(0.95, Math.max(0.05, x)),
      Math.min(0.95, Math.max(0.05, y)),
    ]);
  }
  return vertices;
}

describe("property invariants", () => {
  it("insetPolygon preserves vertex count, bounds, validity, and non-increasing area across 100 random convex polygons", () => {
    const rng = createSeededRng(0x5eed1234);
    for (let i = 0; i < 100; i += 1) {
      const poly = randomConvexPolygon(rng);
      expect(validateNormalizedPolygon(poly).valid).toBe(true);
      const originalArea = polygonArea(poly);

      for (const factor of [0.01, 0.06, 0.15, 0.3, 0.45]) {
        const shrunk = insetPolygon(poly, factor);
        expect(shrunk).toHaveLength(poly.length);
        for (const [x, y] of shrunk) {
          expect(Number.isFinite(x)).toBe(true);
          expect(Number.isFinite(y)).toBe(true);
          expect(x).toBeGreaterThanOrEqual(0);
          expect(x).toBeLessThanOrEqual(1);
          expect(y).toBeGreaterThanOrEqual(0);
          expect(y).toBeLessThanOrEqual(1);
        }
        expect(polygonArea(shrunk)).toBeLessThanOrEqual(originalArea + 1e-6);
        expect(validateNormalizedPolygon(shrunk).valid).toBe(true);
      }
    }
  });

  it("doPolygonsOverlap is symmetric and reflexive across 100 random polygon pairs", () => {
    const rng = createSeededRng(0x1337c0de);
    for (let i = 0; i < 100; i += 1) {
      const polyA = randomConvexPolygon(rng);
      const polyB = randomConvexPolygon(rng);
      expect(doPolygonsOverlap(polyA, polyA)).toBe(true);
      expect(doPolygonsOverlap(polyA, polyB)).toBe(
        doPolygonsOverlap(polyB, polyA),
      );
    }
  });

  it("normalizedToPixel <-> pixelToNormalized round-trip error stays tightly bounded", () => {
    const rng = createSeededRng(0x2026cafe);
    for (let i = 0; i < 100; i += 1) {
      const rect = {
        x: rng() * 200,
        y: rng() * 120,
        width: 100 + rng() * 1820,
        height: 100 + rng() * 980,
      };
      const point = [rng(), rng()] as const;
      const pixel = normalizedToPixel(point, rect);
      const roundTrip = pixelToNormalized(pixel.x, pixel.y, rect);
      const bound = 1 / Math.min(rect.width, rect.height) + 1e-3;
      expect(Math.abs(roundTrip[0] - point[0])).toBeLessThanOrEqual(bound);
      expect(Math.abs(roundTrip[1] - point[1])).toBeLessThanOrEqual(bound);
    }
  });
});
