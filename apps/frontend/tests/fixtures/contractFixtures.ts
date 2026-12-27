import type {
  CameraListResponse,
  ErrorResponse,
  LotOccupancySummary,
  LotSlotsResponse,
  SystemHealthResponse,
  SystemSettingsResponse,
  ViolationListResponse,
  ZoneListResponse,
} from "../../src/api/types";
import rawFixtures from "./api-contract-fixtures.json";

interface ContractFixtureBundle {
  LotOccupancySummary: LotOccupancySummary;
  LotSlotsResponse: LotSlotsResponse;
  CameraListResponse: CameraListResponse;
  ZoneListResponse: ZoneListResponse;
  ViolationListResponse: ViolationListResponse;
  SystemHealthResponse: SystemHealthResponse;
  SystemSettingsResponse: SystemSettingsResponse;
  ErrorResponse: ErrorResponse;
}

const fixtures = rawFixtures as unknown as ContractFixtureBundle;

function cloneFixture<T>(value: T): T {
  return structuredClone(value);
}

export function cloneLotOccupancySummary(): LotOccupancySummary {
  return cloneFixture(fixtures.LotOccupancySummary);
}

export function cloneLotSlotsResponse(): LotSlotsResponse {
  return cloneFixture(fixtures.LotSlotsResponse);
}

export function cloneCameraListResponse(): CameraListResponse {
  return cloneFixture(fixtures.CameraListResponse);
}

export function cloneZoneListResponse(): ZoneListResponse {
  return cloneFixture(fixtures.ZoneListResponse);
}

export function cloneViolationListResponse(): ViolationListResponse {
  return cloneFixture(fixtures.ViolationListResponse);
}

export function cloneSystemHealthResponse(): SystemHealthResponse {
  return cloneFixture(fixtures.SystemHealthResponse);
}

export function cloneSystemSettingsResponse(): SystemSettingsResponse {
  return cloneFixture(fixtures.SystemSettingsResponse);
}

export function cloneErrorResponse(): ErrorResponse {
  return cloneFixture(fixtures.ErrorResponse);
}
