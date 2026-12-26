import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  DEFAULT_REQUEST_TIMEOUT_MS,
  fetchProtectedImageBlob,
  getSystemHealth,
} from "../../src/api/client";
import { parseEventData } from "../../src/api/sse";
import { isAbortError } from "../../src/lib/errors";

describe("api/client security & timeout hardening", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("rejects off-origin, protocol-relative, or backslash image URLs before calling fetch", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const badUrls = [
      "https://evil.test/x.jpg",
      "http://127.0.0.1:8000/api/v1/snapshots/1/image",
      "//evil.test/x.jpg",
      "/api/v1/snapshots/..\\secret.jpg",
      "/other/image.jpg",
    ];

    for (const url of badUrls) {
      await expect(fetchProtectedImageBlob(url)).rejects.toMatchObject({
        name: "ApiError",
        status: 400,
        errorCode: "INVALID_IMAGE_URL",
      });
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("allows same-origin /api/v1/ image URLs and returns image blob", async () => {
    const fetchMock = vi.fn(() =>
      Promise.resolve(
        new Response(new Blob(["jpeg-bytes"], { type: "image/jpeg" }), {
          status: 200,
          headers: { "Content-Type": "image/jpeg" },
        }),
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const blob = await fetchProtectedImageBlob(
      "/api/v1/snapshots/snp-1/image",
    );
    expect(blob.size).toBeGreaterThan(0);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("throws ApiError(408, REQUEST_TIMEOUT) and aborts fetch when request exceeds timeout", async () => {
    vi.useFakeTimers();
    let capturedSignal: AbortSignal | null | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        capturedSignal = init?.signal;
        return new Promise<Response>(() => {
          // Never resolves to simulate hung server
        });
      }),
    );

    const pending = getSystemHealth();
    const assertion = expect(pending).rejects.toSatisfy((error: unknown) => {
      return (
        error instanceof ApiError &&
        error.status === 408 &&
        error.errorCode === "REQUEST_TIMEOUT"
      );
    });

    await vi.advanceTimersByTimeAsync(DEFAULT_REQUEST_TIMEOUT_MS);
    await assertion;
    expect(capturedSignal?.aborted).toBe(true);
  });

  it("preserves AbortError when caller aborts before timeout", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("The operation was aborted.", "AbortError"));
          });
        });
      }),
    );

    const controller = new AbortController();
    const pending = getSystemHealth(controller.signal);
    controller.abort();

    await expect(pending).rejects.toSatisfy((error: unknown) =>
      isAbortError(error),
    );
  });
});

describe("api/sse parseEventData runtime schema guard", () => {
  it("returns null safely for malformed JSON or missing/wrong-type required fields", () => {
    expect(parseEventData("heartbeat", "{not-json")).toBeNull();
    expect(parseEventData("heartbeat", "null")).toBeNull();
    expect(parseEventData("heartbeat", "[]")).toBeNull();

    expect(
      parseEventData(
        "slot_states_updated",
        JSON.stringify({ camera_id: "cam-1", updated_at: "2026-01-01T00:00:00Z" }),
      ),
    ).toBeNull();
    expect(
      parseEventData(
        "slot_states_updated",
        JSON.stringify({ camera_id: 123, updated_at: "2026-01-01T00:00:00Z", slots: [] }),
      ),
    ).toBeNull();

    expect(
      parseEventData("violation_opened", JSON.stringify({ violation: null })),
    ).toBeNull();
    expect(
      parseEventData(
        "violation_opened",
        JSON.stringify({ violation: { violation_id: "v-1" } }),
      ),
    ).toBeNull();

    expect(
      parseEventData(
        "violation_updated",
        JSON.stringify({
          violation_id: "v-1",
          camera_id: "cam-1",
          duration_sec: "20",
          updated_at: "2026-01-01T00:00:00Z",
        }),
      ),
    ).toBeNull();

    expect(
      parseEventData(
        "violation_ended",
        JSON.stringify({
          violation_id: "v-1",
          camera_id: "cam-1",
          duration_sec: 30,
        }),
      ),
    ).toBeNull();

    expect(
      parseEventData(
        "camera_connectivity_changed",
        JSON.stringify({
          camera_id: "cam-1",
          new_connectivity: "UNKNOWN_STATE",
          occurred_at: "2026-01-01T00:00:00Z",
        }),
      ),
    ).toBeNull();
  });

  it("parses valid payloads for every SSE event type", () => {
    expect(
      parseEventData(
        "slot_states_updated",
        JSON.stringify({
          camera_id: "cam-1",
          updated_at: "2026-01-01T00:00:00Z",
          slots: [],
        }),
      ),
    ).not.toBeNull();

    expect(
      parseEventData(
        "violation_opened",
        JSON.stringify({
          violation: { violation_id: "v-1", camera_id: "cam-1" },
        }),
      ),
    ).not.toBeNull();

    expect(
      parseEventData(
        "violation_updated",
        JSON.stringify({
          violation_id: "v-1",
          camera_id: "cam-1",
          duration_sec: 20,
          updated_at: "2026-01-01T00:00:20Z",
        }),
      ),
    ).not.toBeNull();

    expect(
      parseEventData(
        "violation_ended",
        JSON.stringify({
          violation_id: "v-1",
          camera_id: "cam-1",
          ended_at: "2026-01-01T00:00:30Z",
          duration_sec: 30,
        }),
      ),
    ).not.toBeNull();

    expect(
      parseEventData(
        "camera_connectivity_changed",
        JSON.stringify({
          camera_id: "cam-1",
          new_connectivity: "OFFLINE",
          occurred_at: "2026-01-01T00:00:40Z",
        }),
      ),
    ).not.toBeNull();

    expect(
      parseEventData(
        "heartbeat",
        JSON.stringify({ server_time: "2026-01-01T00:00:45Z" }),
      ),
    ).not.toBeNull();
  });
});
