import type { NormalizedPoint, ZoneResponse } from "../api/types";

export interface Size2D {
  width: number;
  height: number;
}

export interface PixelRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface PolygonValidationResult {
  valid: boolean;
  reason: string | null;
}

const EPS = 1e-9;

export function clamp01(value: number): number {
  if (!Number.isFinite(value)) {
    return 0;
  }
  return Math.min(1, Math.max(0, value));
}

export function roundNormalized(value: number): number {
  return Math.round(clamp01(value) * 10000) / 10000;
}

export function computeContainedMediaRect(
  container: Size2D,
  natural: Size2D,
): PixelRect {
  if (
    container.width <= 0 ||
    container.height <= 0 ||
    natural.width <= 0 ||
    natural.height <= 0
  ) {
    return { x: 0, y: 0, width: Math.max(0, container.width), height: Math.max(0, container.height) };
  }
  const scale = Math.min(
    container.width / natural.width,
    container.height / natural.height,
  );
  const width = natural.width * scale;
  const height = natural.height * scale;
  return {
    x: (container.width - width) / 2,
    y: (container.height - height) / 2,
    width,
    height,
  };
}

export function normalizedToPixel(
  point: NormalizedPoint,
  rect: PixelRect,
): { x: number; y: number } {
  return {
    x: rect.x + point[0] * rect.width,
    y: rect.y + point[1] * rect.height,
  };
}

export function pixelToNormalized(
  pixelX: number,
  pixelY: number,
  rect: PixelRect,
): NormalizedPoint {
  if (rect.width <= 0 || rect.height <= 0) {
    return [0, 0];
  }
  return [
    roundNormalized((pixelX - rect.x) / rect.width),
    roundNormalized((pixelY - rect.y) / rect.height),
  ];
}

export function polygonArea(polygon: readonly NormalizedPoint[]): number {
  const n = polygon.length;
  if (n < 3) {
    return 0;
  }
  let sum = 0;
  for (let i = 0; i < n; i += 1) {
    const p1 = polygon[i];
    const p2 = polygon[(i + 1) % n];
    if (!p1 || !p2) {
      continue;
    }
    sum += p1[0] * p2[1] - p2[0] * p1[1];
  }
  return Math.abs(sum) / 2;
}

function orientation(
  a: NormalizedPoint,
  b: NormalizedPoint,
  c: NormalizedPoint,
): number {
  return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
}

function onSegment(
  a: NormalizedPoint,
  b: NormalizedPoint,
  p: NormalizedPoint,
): boolean {
  return (
    Math.min(a[0], b[0]) - EPS <= p[0] &&
    p[0] <= Math.max(a[0], b[0]) + EPS &&
    Math.min(a[1], b[1]) - EPS <= p[1] &&
    p[1] <= Math.max(a[1], b[1]) + EPS
  );
}

function segmentsIntersect(
  a1: NormalizedPoint,
  a2: NormalizedPoint,
  b1: NormalizedPoint,
  b2: NormalizedPoint,
): boolean {
  const o1 = orientation(a1, a2, b1);
  const o2 = orientation(a1, a2, b2);
  const o3 = orientation(b1, b2, a1);
  const o4 = orientation(b1, b2, a2);

  if (
    ((o1 > EPS && o2 < -EPS) || (o1 < -EPS && o2 > EPS)) &&
    ((o3 > EPS && o4 < -EPS) || (o3 < -EPS && o4 > EPS))
  ) {
    return true;
  }
  if (Math.abs(o1) <= EPS && onSegment(a1, a2, b1)) {
    return true;
  }
  if (Math.abs(o2) <= EPS && onSegment(a1, a2, b2)) {
    return true;
  }
  if (Math.abs(o3) <= EPS && onSegment(b1, b2, a1)) {
    return true;
  }
  if (Math.abs(o4) <= EPS && onSegment(b1, b2, a2)) {
    return true;
  }
  return false;
}

function adjacentEdgesOverlap(
  prev: NormalizedPoint,
  shared: NormalizedPoint,
  next: NormalizedPoint,
): boolean {
  if (Math.abs(orientation(prev, shared, next)) > EPS) {
    return false;
  }
  const dx1 = prev[0] - shared[0];
  const dy1 = prev[1] - shared[1];
  const dx2 = next[0] - shared[0];
  const dy2 = next[1] - shared[1];
  return dx1 * dx2 + dy1 * dy2 > EPS;
}

export function validateNormalizedPolygon(
  polygon: readonly NormalizedPoint[],
): PolygonValidationResult {
  const n = polygon.length;
  if (n < 3) {
    return { valid: false, reason: "Đa giác cần tối thiểu 3 đỉnh." };
  }

  for (let i = 0; i < n; i += 1) {
    const pt = polygon[i];
    if (
      !pt ||
      !Number.isFinite(pt[0]) ||
      !Number.isFinite(pt[1]) ||
      pt[0] < 0 ||
      pt[0] > 1 ||
      pt[1] < 0 ||
      pt[1] > 1
    ) {
      return {
        valid: false,
        reason: `Đỉnh ${i + 1} phải có tọa độ (x, y) nằm trong đoạn [0.0, 1.0].`,
      };
    }
  }

  for (let i = 0; i < n; i += 1) {
    const p1 = polygon[i];
    const p2 = polygon[(i + 1) % n];
    if (!p1 || !p2) {
      return { valid: false, reason: "Dữ liệu đỉnh không hợp lệ." };
    }
    if (Math.hypot(p1[0] - p2[0], p1[1] - p2[1]) <= EPS) {
      return {
        valid: false,
        reason: `Hai đỉnh liên tiếp (${i + 1} và ${((i + 1) % n) + 1}) không được trùng nhau.`,
      };
    }
  }

  if (polygonArea(polygon) <= EPS) {
    return {
      valid: false,
      reason: "Đa giác suy biến (các đỉnh thẳng hàng, diện tích bằng 0).",
    };
  }

  for (let i = 0; i < n; i += 1) {
    const prev = polygon[(i + n - 1) % n];
    const shared = polygon[i];
    const next = polygon[(i + 1) % n];
    if (prev && shared && next && adjacentEdgesOverlap(prev, shared, next)) {
      return {
        valid: false,
        reason: `Hai cạnh kề nhau tại đỉnh ${i + 1} bị gập ngược chồng lên nhau.`,
      };
    }
  }

  for (let i = 0; i < n; i += 1) {
    const a1 = polygon[i];
    const a2 = polygon[(i + 1) % n];
    if (!a1 || !a2) {
      continue;
    }
    for (let j = i + 1; j < n; j += 1) {
      if (j === i || j === (i + 1) % n || i === (j + 1) % n) {
        continue;
      }
      const b1 = polygon[j];
      const b2 = polygon[(j + 1) % n];
      if (b1 && b2 && segmentsIntersect(a1, a2, b1, b2)) {
        return {
          valid: false,
          reason: `Cạnh ${i + 1} cắt hoặc chồng lên cạnh ${j + 1}. Đa giác không được tự cắt.`,
        };
      }
    }
  }

  return { valid: true, reason: null };
}

export function polygonCentroid(
  polygon: readonly NormalizedPoint[],
): NormalizedPoint {
  if (polygon.length === 0) {
    return [0.5, 0.5];
  }
  let sx = 0;
  let sy = 0;
  for (const pt of polygon) {
    sx += pt[0];
    sy += pt[1];
  }
  return [sx / polygon.length, sy / polygon.length];
}

function pointInPolygon(
  point: NormalizedPoint,
  polygon: readonly NormalizedPoint[],
): boolean {
  const n = polygon.length;
  if (n < 3) {
    return false;
  }
  const [px, py] = point;
  let inside = false;
  for (let i = 0, j = n - 1; i < n; j = i, i += 1) {
    const pi = polygon[i];
    const pj = polygon[j];
    if (!pi || !pj) {
      continue;
    }
    if (Math.abs(orientation(pi, pj, point)) <= EPS && onSegment(pi, pj, point)) {
      return true;
    }
    const [xi, yi] = pi;
    const [xj, yj] = pj;
    const crosses =
      yi > py !== yj > py &&
      px < ((xj - xi) * (py - yi)) / (yj - yi) + xi;
    if (crosses) {
      inside = !inside;
    }
  }
  return inside;
}

function polygonBounds(polygon: readonly NormalizedPoint[]): {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
} {
  let minX = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const pt of polygon) {
    if (pt[0] < minX) {
      minX = pt[0];
    }
    if (pt[0] > maxX) {
      maxX = pt[0];
    }
    if (pt[1] < minY) {
      minY = pt[1];
    }
    if (pt[1] > maxY) {
      maxY = pt[1];
    }
  }
  return { minX, maxX, minY, maxY };
}

export function insetPolygon(
  polygon: readonly NormalizedPoint[],
  ratio = 0.06,
): NormalizedPoint[] {
  const copy = polygon.map((pt): NormalizedPoint => [pt[0], pt[1]]);
  if (
    copy.length < 3 ||
    !Number.isFinite(ratio) ||
    ratio <= 0 ||
    ratio >= 0.5
  ) {
    return copy;
  }
  const [cx, cy] = polygonCentroid(copy);
  const factor = 1 - ratio;
  const shrunk = copy.map(
    (pt): NormalizedPoint => [
      roundNormalized(cx + (pt[0] - cx) * factor),
      roundNormalized(cy + (pt[1] - cy) * factor),
    ],
  );
  if (!validateNormalizedPolygon(shrunk).valid) {
    return copy;
  }
  return shrunk;
}

export function doPolygonsOverlap(
  a: readonly NormalizedPoint[],
  b: readonly NormalizedPoint[],
): boolean {
  if (a.length < 3 || b.length < 3) {
    return false;
  }
  const boundsA = polygonBounds(a);
  const boundsB = polygonBounds(b);
  if (
    boundsA.maxX + EPS < boundsB.minX ||
    boundsB.maxX + EPS < boundsA.minX ||
    boundsA.maxY + EPS < boundsB.minY ||
    boundsB.maxY + EPS < boundsA.minY
  ) {
    return false;
  }

  for (let i = 0; i < a.length; i += 1) {
    const a1 = a[i];
    const a2 = a[(i + 1) % a.length];
    if (!a1 || !a2) {
      continue;
    }
    for (let j = 0; j < b.length; j += 1) {
      const b1 = b[j];
      const b2 = b[(j + 1) % b.length];
      if (b1 && b2 && segmentsIntersect(a1, a2, b1, b2)) {
        return true;
      }
    }
  }

  for (const pt of a) {
    if (pointInPolygon(pt, b)) {
      return true;
    }
  }
  for (const pt of b) {
    if (pointInPolygon(pt, a)) {
      return true;
    }
  }
  return false;
}

export function findOverlappingSlotLabels(
  candidatePolygon: readonly NormalizedPoint[],
  zones: readonly Pick<
    ZoneResponse,
    "zone_id" | "label" | "zone_type" | "polygon"
  >[],
  excludeZoneId?: string | null,
): string[] {
  if (candidatePolygon.length < 3) {
    return [];
  }
  const overlapping: string[] = [];
  for (const zone of zones) {
    if (zone.zone_type !== "PARKING_SLOT") {
      continue;
    }
    if (excludeZoneId && zone.zone_id === excludeZoneId) {
      continue;
    }
    if (doPolygonsOverlap(candidatePolygon, zone.polygon)) {
      overlapping.push(zone.label);
    }
  }
  return overlapping.sort((a, b) =>
    a.localeCompare(b, "vi", { numeric: true }),
  );
}

export function translatePolygonClamped(
  polygon: readonly NormalizedPoint[],
  dx: number,
  dy: number,
): NormalizedPoint[] {
  if (polygon.length === 0) {
    return [];
  }
  let minX = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const pt of polygon) {
    if (pt[0] < minX) {
      minX = pt[0];
    }
    if (pt[0] > maxX) {
      maxX = pt[0];
    }
    if (pt[1] < minY) {
      minY = pt[1];
    }
    if (pt[1] > maxY) {
      maxY = pt[1];
    }
  }
  const safeDx = Number.isFinite(dx) ? dx : 0;
  const safeDy = Number.isFinite(dy) ? dy : 0;
  const clampedDx = Math.min(1 - maxX, Math.max(-minX, safeDx));
  const clampedDy = Math.min(1 - maxY, Math.max(-minY, safeDy));
  return polygon.map(
    (pt): NormalizedPoint => [
      roundNormalized(pt[0] + clampedDx),
      roundNormalized(pt[1] + clampedDy),
    ],
  );
}

function maxPolygonCoordDiff(
  a: readonly NormalizedPoint[],
  b: readonly NormalizedPoint[],
): number {
  let maxDiff = 0;
  for (let i = 0; i < a.length; i += 1) {
    const pa = a[i];
    const pb = b[i];
    if (!pa || !pb) {
      continue;
    }
    const diff = Math.max(Math.abs(pa[0] - pb[0]), Math.abs(pa[1] - pb[1]));
    if (diff > maxDiff) {
      maxDiff = diff;
    }
  }
  return maxDiff;
}

export function duplicatePolygonOffset(
  polygon: readonly NormalizedPoint[],
  dx = 0.03,
  dy = 0.03,
): NormalizedPoint[] {
  if (polygon.length === 0) {
    return [];
  }
  const shifted = translatePolygonClamped(polygon, dx, dy);
  if ((dx !== 0 || dy !== 0) && maxPolygonCoordDiff(polygon, shifted) < 1e-4) {
    return translatePolygonClamped(polygon, -dx, -dy);
  }
  return shifted;
}

export {
  formatDuration,
  formatLocalTime,
  toUtcSecondIso,
} from "./format";
