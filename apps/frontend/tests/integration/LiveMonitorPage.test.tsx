import {
  act,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  CameraListResponse,
  LotOccupancySummary,
  LotSlotsResponse,
  ViolationListResponse,
  ViolationResponse,
  ZoneListResponse,
} from "../../src/api/types";
import { formatLocalTime } from "../../src/lib/format";
import { subscribeMonitoringEvents } from "../../src/api/sse";
import { CameraFeedCard } from "../../src/features/live-monitor/CameraFeedCard";
import { LiveMonitorPage } from "../../src/features/live-monitor/LiveMonitorPage";
import { useLiveMonitor } from "../../src/features/live-monitor/useLiveMonitor";

type Listener = (event: Event) => void;

class FakeEventSource {
  public static instances: FakeEventSource[] = [];
  public readonly url: string;
  public readonly withCredentials: boolean;
  public closeCount = 0;
  private readonly listeners = new Map<string, Set<Listener>>();

  constructor(url: string | URL, init?: EventSourceInit) {
    this.url = String(url);
    this.withCredentials = init?.withCredentials ?? false;
    FakeEventSource.instances.push(this);
  }

  public addEventListener(type: string, listener: EventListenerOrEventListenerObject): void {
    const fn: Listener =
      typeof listener === "function"
        ? listener
        : (event: Event) => {
            listener.handleEvent(event);
          };
    let set = this.listeners.get(type);
    if (!set) {
      set = new Set();
      this.listeners.set(type, set);
    }
    set.add(fn);
  }

  public removeEventListener(type: string, listener: EventListenerOrEventListenerObject): void {
    const set = this.listeners.get(type);
    if (!set) {
      return;
    }
    if (typeof listener === "function") {
      set.delete(listener);
    }
  }

  public dispatchNamedEvent(type: string, data: unknown): void {
    const event = new MessageEvent(type, { data: JSON.stringify(data) });
    const set = this.listeners.get(type);
    if (!set) {
      return;
    }
    for (const fn of set) {
      fn(event);
    }
  }

  public dispatchLifecycleEvent(type: "open" | "error"): void {
    const event = new Event(type);
    const set = this.listeners.get(type);
    if (!set) {
      return;
    }
    for (const fn of set) {
      fn(event);
    }
  }

  public close(): void {
    this.closeCount += 1;
  }
}

const SAMPLE_CAMERAS: CameraListResponse = {
  items: [
    {
      camera_id: "cam-1",
      lot_id: "default-lot",
      name: "Camera Cổng A",
      source_type: "RTSP",
      source_uri_masked: "rtsp://***@192.168.1.10/stream",
      loop_enabled: false,
      enabled: true,
      connectivity: "ONLINE",
      last_frame_at: "2026-12-24T10:00:00Z",
      last_heartbeat_at: "2026-12-24T10:00:00Z",
      last_error_message: null,
      created_at: "2026-12-24T09:00:00Z",
      updated_at: "2026-12-24T10:00:00Z",
    },
  ],
};

const SAMPLE_SLOTS: LotSlotsResponse = {
  lot_id: "default-lot",
  updated_at: "2026-12-24T10:00:00Z",
  items: [
    {
      zone_id: "z-1",
      camera_id: "cam-1",
      label: "A-01",
      polygon: [
        [0.1, 0.1],
        [0.3, 0.1],
        [0.3, 0.4],
        [0.1, 0.4],
      ],
      status: "EMPTY",
      confidence: 0.92,
      camera_connectivity: "ONLINE",
      updated_at: "2026-12-24T10:00:00Z",
    },
    {
      zone_id: "z-2",
      camera_id: "cam-1",
      label: "A-02",
      polygon: [
        [0.35, 0.1],
        [0.55, 0.1],
        [0.55, 0.4],
        [0.35, 0.4],
      ],
      status: "OCCUPIED",
      confidence: 0.95,
      camera_connectivity: "ONLINE",
      updated_at: "2026-12-24T10:00:00Z",
    },
    {
      zone_id: "z-3",
      camera_id: "cam-1",
      label: "A-03",
      polygon: [
        [0.6, 0.1],
        [0.8, 0.1],
        [0.8, 0.4],
        [0.6, 0.4],
      ],
      status: "UNKNOWN",
      confidence: null,
      camera_connectivity: "ONLINE",
      updated_at: "2026-12-24T10:00:00Z",
    },
  ],
};

const SAMPLE_SUMMARY: LotOccupancySummary = {
  lot_id: "default-lot",
  lot_name: "Bãi xe trung tâm",
  active_cameras: 1,
  online_cameras: 1,
  total_slots: 3,
  empty_slots: 1,
  occupied_slots: 1,
  unknown_slots: 1,
  updated_at: "2026-12-24T10:00:00Z",
  cameras: [
    {
      camera_id: "cam-1",
      lot_id: "default-lot",
      camera_name: "Camera Cổng A",
      enabled: true,
      connectivity: "ONLINE",
      last_frame_at: "2026-12-24T10:00:00Z",
      total_slots: 3,
      empty_slots: 1,
      occupied_slots: 1,
      unknown_slots: 1,
      updated_at: "2026-12-24T10:00:00Z",
    },
  ],
};

const SAMPLE_NO_PARKING_ZONES: ZoneListResponse = {
  items: [
    {
      zone_id: "np-1",
      camera_id: "cam-1",
      label: "NP-01",
      zone_type: "NO_PARKING",
      polygon: [
        [0.05, 0.55],
        [0.25, 0.55],
        [0.25, 0.85],
        [0.05, 0.85],
      ],
      violation_threshold_sec: 15,
      created_at: "2026-12-24T09:00:00Z",
      updated_at: "2026-12-24T09:00:00Z",
    },
  ],
};

const SAMPLE_VIOLATIONS: ViolationListResponse = {
  items: [],
  pagination: {
    limit: 50,
    next_cursor: null,
    has_more: false,
  },
};

function makeJsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

describe("LiveMonitorPage", () => {
  const originalEventSource = globalThis.EventSource;
  const originalRaf = window.requestAnimationFrame;
  const originalCancelRaf = window.cancelAnimationFrame;

  beforeEach(() => {
    window.localStorage.clear();
    FakeEventSource.instances = [];
    globalThis.EventSource = FakeEventSource as unknown as typeof EventSource;
    window.requestAnimationFrame = (cb: FrameRequestCallback): number => {
      return window.setTimeout(() => {
        cb(performance.now());
      }, 0);
    };
    window.cancelAnimationFrame = (id: number): void => {
      window.clearTimeout(id);
    };

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url.includes("/summary")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_SUMMARY));
        }
        if (url.includes("/slots")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_SLOTS));
        }
        if (url.includes("/zones")) {
          return Promise.resolve(
            makeJsonResponse(
              url.includes("/cameras/cam-1/zones")
                ? SAMPLE_NO_PARKING_ZONES
                : { items: [] },
            ),
          );
        }
        if (url.includes("/cameras")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_CAMERAS));
        }
        if (method === "PATCH" && url.includes("/violations/vio-1")) {
          const acknowledged: ViolationResponse = {
            violation_id: "vio-1",
            camera_id: "cam-1",
            zone_id: "np-1",
            camera_name_snapshot: "Camera Cổng A",
            zone_label_snapshot: "NP-01",
            started_at: "2026-12-24T10:01:00Z",
            detected_at: "2026-12-24T10:01:15Z",
            ended_at: null,
            termination_reason: null,
            duration_sec: 25,
            status: "ACKNOWLEDGED",
            acknowledged_at: "2026-12-24T10:01:30Z",
            resolved_at: null,
            snapshot: null,
          };
          return Promise.resolve(makeJsonResponse(acknowledged));
        }
        if (url.includes("/violations")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_VIOLATIONS));
        }
        return Promise.resolve(new Response("Not Found", { status: 404 }));
      }),
    );
  });

  afterEach(() => {
    window.localStorage.clear();
    globalThis.EventSource = originalEventSource;
    window.requestAnimationFrame = originalRaf;
    window.cancelAnimationFrame = originalCancelRaf;
    vi.unstubAllGlobals();
  });

  it("renders UNKNOWN KPI strictly separate from EMPTY with icon and label", async () => {
    render(<LiveMonitorPage onNavigate={vi.fn()} />);

    const kpiEmpty = await screen.findByTestId("kpi-empty");
    const kpiOccupied = screen.getByTestId("kpi-occupied");
    const kpiUnknown = screen.getByTestId("kpi-unknown");

    expect(kpiEmpty.querySelector('svg[aria-hidden="true"]')).not.toBeNull();
    expect(within(kpiEmpty).getAllByText("Trống")).toHaveLength(1);
    expect(within(kpiEmpty).getByText("1")).toBeInTheDocument();

    expect(kpiOccupied.querySelector('svg[aria-hidden="true"]')).not.toBeNull();
    expect(within(kpiOccupied).getAllByText("Đã đỗ")).toHaveLength(1);
    expect(within(kpiOccupied).getByText("1")).toBeInTheDocument();

    expect(kpiUnknown.querySelector('svg[aria-hidden="true"]')).not.toBeNull();
    expect(within(kpiUnknown).getAllByText("Không xác định")).toHaveLength(1);
    expect(within(kpiUnknown).getByText("1")).toBeInTheDocument();

    expect(screen.getByTestId("noparking-overlay-np-1")).toBeInTheDocument();
  });

  it("deep-links to Zone Editor for the clicked camera and marks urgent alerts layout", async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    const { container } = render(<LiveMonitorPage onNavigate={onNavigate} />);

    const cameraCard = await screen.findByTestId("camera-card-cam-1");
    await user.click(
      within(cameraCard).getByRole("button", { name: "Thiết kế vùng" }),
    );
    expect(onNavigate).toHaveBeenCalledWith("/zones?camera=cam-1");

    const source = FakeEventSource.instances[0];
    act(() => {
      source?.dispatchNamedEvent("violation_opened", {
        violation: {
          violation_id: "vio-urgent",
          camera_id: "cam-1",
          zone_id: "np-1",
          camera_name_snapshot: "Camera Cổng A",
          zone_label_snapshot: "NP-01",
          started_at: "2026-12-24T10:01:00Z",
          detected_at: "2026-12-24T10:01:15Z",
          ended_at: null,
          termination_reason: null,
          duration_sec: 20,
          status: "OPEN",
          acknowledged_at: null,
          resolved_at: null,
          snapshot: null,
        } satisfies ViolationResponse,
      });
    });

    await waitFor(() => {
      expect(
        container.querySelector(".live-monitor__content--has-alerts"),
      ).not.toBeNull();
    });
  });

  it("updates KPI, last_frame_at, and forces UNKNOWN on SSE events", async () => {
    render(<LiveMonitorPage onNavigate={vi.fn()} />);
    await screen.findByTestId("kpi-empty");

    const source = FakeEventSource.instances[0];
    expect(source).toBeDefined();

    const newViolation: ViolationResponse = {
      violation_id: "vio-1",
      camera_id: "cam-1",
      zone_id: "np-1",
      camera_name_snapshot: "Camera Cổng A",
      zone_label_snapshot: "NP-01",
      started_at: "2026-12-24T10:01:00Z",
      detected_at: "2026-12-24T10:01:15Z",
      ended_at: null,
      termination_reason: null,
      duration_sec: 15,
      status: "OPEN",
      acknowledged_at: null,
      resolved_at: null,
      snapshot: null,
    };

    act(() => {
      source?.dispatchNamedEvent("heartbeat", {
        server_time: "2026-12-24T10:01:00Z",
      });
      source?.dispatchNamedEvent("slot_states_updated", {
        camera_id: "cam-1",
        updated_at: "2026-12-24T10:01:05Z",
        slots: [
          {
            zone_id: "z-3",
            status: "EMPTY",
            confidence: 0.91,
            updated_at: "2026-12-24T10:01:05Z",
          },
        ],
      });
      source?.dispatchNamedEvent("violation_opened", {
        violation: newViolation,
      });
    });

    await waitFor(() => {
      expect(within(screen.getByTestId("kpi-empty")).getByText("2")).toBeInTheDocument();
      expect(within(screen.getByTestId("kpi-unknown")).getByText("0")).toBeInTheDocument();
      expect(screen.getByTestId("open-violation-vio-1")).toBeInTheDocument();
      expect(
        screen.getByText(
          `Khung cuối: ${formatLocalTime("2026-12-24T10:01:15Z")}`,
        ),
      ).toBeInTheDocument();
    });

    act(() => {
      source?.dispatchNamedEvent("violation_updated", {
        violation_id: "vio-1",
        camera_id: "cam-1",
        zone_id: "np-1",
        duration_sec: 25,
        updated_at: "2026-12-24T10:01:25Z",
      });
    });

    await waitFor(() => {
      expect(
        screen.getByText(
          `Khung cuối: ${formatLocalTime("2026-12-24T10:01:25Z")}`,
        ),
      ).toBeInTheDocument();
    });

    act(() => {
      source?.dispatchNamedEvent("camera_connectivity_changed", {
        camera_id: "cam-1",
        previous_connectivity: "ONLINE",
        new_connectivity: "OFFLINE",
        occurred_at: "2026-12-24T10:02:00Z",
      });
    });

    await waitFor(() => {
      expect(within(screen.getByTestId("kpi-empty")).getByText("0")).toBeInTheDocument();
      expect(within(screen.getByTestId("kpi-occupied")).getByText("0")).toBeInTheDocument();
      expect(within(screen.getByTestId("kpi-unknown")).getByText("3")).toBeInTheDocument();
    });

    expect(screen.getByTestId("slot-overlay-z-1")).toHaveAttribute(
      "data-status",
      "UNKNOWN",
    );
    expect(screen.getByTestId("slot-overlay-z-2")).toHaveAttribute(
      "data-status",
      "UNKNOWN",
    );
  });

  it("opens ViolationDetailModal from open violations and removes violation after status update", async () => {
    const user = userEvent.setup();
    render(<LiveMonitorPage onNavigate={vi.fn()} />);
    await screen.findByTestId("kpi-empty");

    const source = FakeEventSource.instances[0];
    const openViolation: ViolationResponse = {
      violation_id: "vio-1",
      camera_id: "cam-1",
      zone_id: "np-1",
      camera_name_snapshot: "Camera Cổng A",
      zone_label_snapshot: "NP-01",
      started_at: "2026-12-24T10:01:00Z",
      detected_at: "2026-12-24T10:01:15Z",
      ended_at: null,
      termination_reason: null,
      duration_sec: 25,
      status: "OPEN",
      acknowledged_at: null,
      resolved_at: null,
      snapshot: null,
    };

    act(() => {
      source?.dispatchNamedEvent("violation_opened", {
        violation: openViolation,
      });
    });

    const alertItem = await screen.findByTestId("open-violation-vio-1");
    await user.click(
      within(alertItem).getByRole("button", { name: "Xem chi tiết" }),
    );

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("vio-1")).toBeInTheDocument();

    await user.click(
      within(dialog).getByRole("button", { name: "Xác nhận đã thấy" }),
    );

    await waitFor(() => {
      expect(
        screen.queryByTestId("open-violation-vio-1"),
      ).not.toBeInTheDocument();
    });
    expect(await within(dialog).findByText("Đã xác nhận")).toBeInTheDocument();
  });

  it("live-updates open ViolationDetailModal on SSE violation_updated and violation_ended", async () => {
    const user = userEvent.setup();
    render(<LiveMonitorPage onNavigate={vi.fn()} />);
    await screen.findByTestId("kpi-empty");

    const source = FakeEventSource.instances[0];
    const openViolation: ViolationResponse = {
      violation_id: "vio-1",
      camera_id: "cam-1",
      zone_id: "np-1",
      camera_name_snapshot: "Camera Cổng A",
      zone_label_snapshot: "NP-01",
      started_at: "2026-12-24T10:01:00Z",
      detected_at: "2026-12-24T10:01:15Z",
      ended_at: null,
      termination_reason: null,
      duration_sec: 25,
      status: "OPEN",
      acknowledged_at: null,
      resolved_at: null,
      snapshot: null,
    };

    act(() => {
      source?.dispatchNamedEvent("violation_opened", {
        violation: openViolation,
      });
    });

    const alertItem = await screen.findByTestId("open-violation-vio-1");
    await user.click(
      within(alertItem).getByRole("button", { name: "Xem chi tiết" }),
    );

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("25s")).toBeInTheDocument();
    expect(within(dialog).getByText("Đang diễn ra")).toBeInTheDocument();

    act(() => {
      source?.dispatchNamedEvent("violation_updated", {
        violation_id: "vio-1",
        camera_id: "cam-1",
        zone_id: "np-1",
        duration_sec: 40,
        updated_at: "2026-12-24T10:01:40Z",
      });
    });

    await waitFor(() => {
      expect(within(dialog).getByText("40s")).toBeInTheDocument();
    });

    act(() => {
      source?.dispatchNamedEvent("violation_ended", {
        violation_id: "vio-1",
        camera_id: "cam-1",
        zone_id: "np-1",
        ended_at: "2026-12-24T10:01:45Z",
        termination_reason: "VEHICLE_LEFT",
        duration_sec: 45,
      });
    });

    await waitFor(() => {
      expect(within(dialog).getByText("45s")).toBeInTheDocument();
      expect(within(dialog).getByText("Xe rời vùng")).toBeInTheDocument();
    });
  });

  it("closes EventSource once and clears MJPEG img src on unmount", async () => {
    const { unmount } = render(<LiveMonitorPage onNavigate={vi.fn()} />);

    const img = (await screen.findByAltText(
      "Luồng camera trực tiếp Camera Cổng A",
    )) as HTMLImageElement;
    expect(img.getAttribute("src")).toBe("/api/v1/cameras/cam-1/stream");

    const source = FakeEventSource.instances[0];
    expect(source).toBeDefined();

    unmount();

    expect(source?.closeCount).toBe(1);
    expect(img.getAttribute("src")).toBeNull();
  });

  it("shows Mất tín hiệu badge for CAMERA_OFFLINE violation instead of Đã rời vùng", async () => {
    render(<LiveMonitorPage onNavigate={vi.fn()} />);
    await screen.findByTestId("kpi-empty");

    const source = FakeEventSource.instances[0];
    act(() => {
      source?.dispatchNamedEvent("violation_opened", {
        violation: {
          violation_id: "vio-offline",
          camera_id: "cam-1",
          zone_id: "np-1",
          camera_name_snapshot: "Camera Cổng A",
          zone_label_snapshot: "NP-01",
          started_at: "2026-12-24T10:01:00Z",
          detected_at: "2026-12-24T10:01:15Z",
          ended_at: "2026-12-24T10:02:00Z",
          termination_reason: "CAMERA_OFFLINE",
          duration_sec: 60,
          status: "OPEN",
          acknowledged_at: null,
          resolved_at: null,
          snapshot: null,
        } satisfies ViolationResponse,
      });
    });

    const item = await screen.findByTestId("open-violation-vio-offline");
    expect(within(item).getByText("Mất tín hiệu")).toBeInTheDocument();
    expect(within(item).queryByText("Đã rời vùng")).not.toBeInTheDocument();
  });

  it("re-syncs snapshot data silently when SSE reconnects and supports MJPEG manual retry and label toggle", async () => {
    const user = userEvent.setup();
    render(<LiveMonitorPage onNavigate={vi.fn()} />);

    const img = (await screen.findByAltText(
      "Luồng camera trực tiếp Camera Cổng A",
    )) as HTMLImageElement;
    const fetchMock = vi.mocked(globalThis.fetch);
    const initialCalls = fetchMock.mock.calls.length;

    const source = FakeEventSource.instances[0];
    act(() => {
      source?.dispatchLifecycleEvent("error");
      source?.dispatchLifecycleEvent("open");
    });

    await waitFor(() => {
      expect(fetchMock.mock.calls.length).toBeGreaterThan(initialCalls);
    });

    await user.click(screen.getByRole("button", { name: "Ẩn nhãn" }));
    expect(
      within(screen.getByTestId("slot-overlay-z-1")).queryByText("✓ A-01"),
    ).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Hiện nhãn" }));
    expect(
      within(screen.getByTestId("slot-overlay-z-1")).getByText("✓ A-01"),
    ).toBeInTheDocument();

    act(() => {
      img.dispatchEvent(new Event("error"));
    });

    const retryBtn = await screen.findByRole("button", {
      name: "Thử kết nối lại",
    });
    await user.click(retryBtn);

    expect(img.getAttribute("src")).toBe("/api/v1/cameras/cam-1/stream?r=1");
  });

  it("auto-retries MJPEG with backoff up to 5 times, shows exhausted state, and keeps overlay non-blocking", () => {
    vi.useFakeTimers();
    try {
      const cam = SAMPLE_CAMERAS.items[0];
      if (!cam) {
        throw new Error("Missing sample camera");
      }
      const { container } = render(
        <CameraFeedCard
          camera={cam}
          slots={SAMPLE_SLOTS.items}
          noParkingZones={SAMPLE_NO_PARKING_ZONES.items}
        />,
      );

      const overlaySvg = container.querySelector("svg.media-frame__overlay");
      expect(overlaySvg).toHaveClass("polygon-overlay");

      const img = screen.getByAltText(
        "Luồng camera trực tiếp Camera Cổng A",
      ) as HTMLImageElement;
      expect(img.getAttribute("src")).toBe("/api/v1/cameras/cam-1/stream");

      const expectedDelays = [2000, 4000, 8000, 15000, 15000];
      for (let i = 0; i < expectedDelays.length; i += 1) {
        act(() => {
          img.dispatchEvent(new Event("error"));
        });
        const statusBox = screen.getByRole("status");
        expect(statusBox).toHaveClass("camera-card__placeholder--error");
        expect(
          screen.getByText("Đang tự động thử kết nối lại từ bộ xử lý video."),
        ).toBeInTheDocument();

        act(() => {
          vi.advanceTimersByTime(expectedDelays[i] ?? 2000);
        });
        expect(img.getAttribute("src")).toBe(
          `/api/v1/cameras/cam-1/stream?r=${i + 1}`,
        );
      }

      act(() => {
        img.dispatchEvent(new Event("error"));
      });
      expect(
        screen.getByText(/Đã dừng tự động thử lại sau 5 lần/),
      ).toBeInTheDocument();

      act(() => {
        vi.advanceTimersByTime(30000);
      });
      expect(img.getAttribute("src")).toBe("/api/v1/cameras/cam-1/stream?r=5");

      act(() => {
        screen.getByRole("button", { name: "Thử kết nối lại" }).click();
      });
      expect(img.getAttribute("src")).toBe("/api/v1/cameras/cam-1/stream?r=6");
    } finally {
      vi.useRealTimers();
    }
  });

  it("clears initial load error when SSE reconnect re-sync succeeds", async () => {
    let summaryAttempts = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/summary")) {
          summaryAttempts += 1;
          if (summaryAttempts === 1) {
            return Promise.resolve(
              new Response(
                JSON.stringify({
                  error_code: "INTERNAL_ERROR",
                  message: "Backend temporarily unavailable",
                  details: [],
                  request_id: "req-err",
                }),
                { status: 500, headers: { "Content-Type": "application/json" } },
              ),
            );
          }
          return Promise.resolve(makeJsonResponse(SAMPLE_SUMMARY));
        }
        if (url.includes("/slots")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_SLOTS));
        }
        if (url.includes("/zones")) {
          return Promise.resolve(
            makeJsonResponse(
              url.includes("/cameras/cam-1/zones")
                ? SAMPLE_NO_PARKING_ZONES
                : { items: [] },
            ),
          );
        }
        if (url.includes("/cameras")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_CAMERAS));
        }
        if (url.includes("/violations")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_VIOLATIONS));
        }
        return Promise.resolve(new Response("Not Found", { status: 404 }));
      }),
    );

    render(<LiveMonitorPage onNavigate={vi.fn()} />);

    expect(
      await screen.findByText("Không thể tải màn hình giám sát"),
    ).toBeInTheDocument();

    const source = FakeEventSource.instances[0];
    act(() => {
      source?.dispatchLifecycleEvent("error");
      source?.dispatchLifecycleEvent("open");
    });

    await waitFor(() => {
      expect(screen.getByTestId("kpi-empty")).toBeInTheDocument();
      expect(
        screen.queryByText("Không thể tải màn hình giám sát"),
      ).not.toBeInTheDocument();
    });
  });

  it("forces SSE reconnect via inactivity watchdog when no events arrive within timeout", () => {
    vi.useFakeTimers();
    try {
      const states: string[] = [];
      const unsubscribe = subscribeMonitoringEvents({
        lotId: "default-lot",
        inactivityTimeoutMs: 45_000,
        onBatch: vi.fn(),
        onConnectionStateChange: (state) => {
          states.push(state);
        },
      });

      expect(FakeEventSource.instances).toHaveLength(1);
      const firstSource = FakeEventSource.instances[0];
      expect(firstSource).toBeDefined();

      firstSource?.dispatchLifecycleEvent("open");
      vi.advanceTimersByTime(30_000);
      firstSource?.dispatchNamedEvent("heartbeat", {
        server_time: "2026-12-24T10:00:30Z",
      });

      vi.advanceTimersByTime(30_000);
      expect(FakeEventSource.instances).toHaveLength(1);
      expect(firstSource?.closeCount).toBe(0);

      vi.advanceTimersByTime(15_000);
      expect(firstSource?.closeCount).toBe(1);
      expect(FakeEventSource.instances).toHaveLength(2);
      expect(states[states.length - 1]).toBe("reconnecting");

      unsubscribe();
      expect(FakeEventSource.instances[1]?.closeCount).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not overwrite camera last_frame_at on violation_ended with CAMERA_OFFLINE", async () => {
    render(<LiveMonitorPage onNavigate={vi.fn()} />);
    await screen.findByTestId("kpi-empty");

    const source = FakeEventSource.instances[0];
    const initialFrameText = `Khung cuối: ${formatLocalTime("2026-12-24T10:00:00Z")}`;
    expect(screen.getByText(initialFrameText)).toBeInTheDocument();

    act(() => {
      source?.dispatchNamedEvent("violation_opened", {
        violation: {
          violation_id: "vio-cam-drop",
          camera_id: "cam-1",
          zone_id: "np-1",
          camera_name_snapshot: "Camera Cổng A",
          zone_label_snapshot: "NP-01",
          started_at: "2026-12-24T10:00:00Z",
          detected_at: "2026-12-24T10:00:00Z",
          ended_at: null,
          termination_reason: null,
          duration_sec: 15,
          status: "OPEN",
          acknowledged_at: null,
          resolved_at: null,
          snapshot: null,
        } satisfies ViolationResponse,
      });
    });

    await screen.findByTestId("open-violation-vio-cam-drop");

    act(() => {
      source?.dispatchNamedEvent("violation_ended", {
        violation_id: "vio-cam-drop",
        camera_id: "cam-1",
        zone_id: "np-1",
        ended_at: "2026-12-24T10:05:00Z",
        termination_reason: "CAMERA_OFFLINE",
        duration_sec: 300,
      });
    });

    await waitFor(() => {
      expect(
        within(screen.getByTestId("open-violation-vio-cam-drop")).getByText(
          "Mất tín hiệu",
        ),
      ).toBeInTheDocument();
    });

    expect(screen.getByText(initialFrameText)).toBeInTheDocument();
    expect(
      screen.queryByText(
        `Khung cuối: ${formatLocalTime("2026-12-24T10:05:00Z")}`,
      ),
    ).not.toBeInTheDocument();
  });

  it("resets slot confidence to null on OFFLINE transition and offline slot_states_updated (BR-05)", async () => {
    const { result, unmount } = renderHook(() => useLiveMonitor());

    await waitFor(() => {
      expect(result.current.loading).toBe(false);
    });
    expect(
      result.current.slots.find((s) => s.zone_id === "z-1")?.confidence,
    ).toBe(0.92);

    const source = FakeEventSource.instances[0];
    act(() => {
      source?.dispatchNamedEvent("camera_connectivity_changed", {
        camera_id: "cam-1",
        previous_connectivity: "ONLINE",
        new_connectivity: "OFFLINE",
        occurred_at: "2026-12-24T10:03:00Z",
      });
    });

    await waitFor(() => {
      expect(result.current.slots).toHaveLength(3);
      for (const slot of result.current.slots) {
        expect(slot.status).toBe("UNKNOWN");
        expect(slot.confidence).toBeNull();
      }
    });

    act(() => {
      source?.dispatchNamedEvent("slot_states_updated", {
        camera_id: "cam-1",
        updated_at: "2026-12-24T10:03:05Z",
        slots: [
          {
            zone_id: "z-1",
            status: "OCCUPIED",
            confidence: 0.91,
            updated_at: "2026-12-24T10:03:05Z",
          },
        ],
      });
    });

    await waitFor(() => {
      const slotZ1 = result.current.slots.find((s) => s.zone_id === "z-1");
      expect(slotZ1?.updated_at).toBe("2026-12-24T10:03:05Z");
      expect(slotZ1?.status).toBe("UNKNOWN");
      expect(slotZ1?.confidence).toBeNull();
    });

    unmount();
  });

  it("skips onBatch for pure heartbeat SSE events while marking connected and resetting inactivity watchdog", () => {
    vi.useFakeTimers();
    try {
      const onBatch = vi.fn();
      const states: string[] = [];
      const unsubscribe = subscribeMonitoringEvents({
        lotId: "default-lot",
        inactivityTimeoutMs: 45_000,
        onBatch,
        onConnectionStateChange: (state) => {
          states.push(state);
        },
      });

      const source = FakeEventSource.instances[0];
      expect(source).toBeDefined();

      vi.advanceTimersByTime(30_000);
      source?.dispatchNamedEvent("heartbeat", {
        server_time: "2026-12-24T10:00:30Z",
      });

      vi.advanceTimersByTime(50);
      expect(onBatch).not.toHaveBeenCalled();
      expect(states[states.length - 1]).toBe("connected");

      vi.advanceTimersByTime(30_000);
      expect(FakeEventSource.instances).toHaveLength(1);
      expect(source?.closeCount).toBe(0);

      unsubscribe();
    } finally {
      vi.useRealTimers();
    }
  });

  it("clears img src cleanly on pause/unmount without triggering false streamError", () => {
    const cam = SAMPLE_CAMERAS.items[0];
    if (!cam) {
      throw new Error("Missing sample camera");
    }
    const { rerender } = render(
      <CameraFeedCard
        camera={cam}
        slots={SAMPLE_SLOTS.items}
        noParkingZones={SAMPLE_NO_PARKING_ZONES.items}
      />,
    );

    const img = screen.getByAltText(
      "Luồng camera trực tiếp Camera Cổng A",
    ) as HTMLImageElement;
    const srcAssignments: string[] = [];
    const originalDesc = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "src",
    );
    Object.defineProperty(img, "src", {
      configurable: true,
      get() {
        return originalDesc?.get?.call(this) ?? "";
      },
      set(value: string) {
        srcAssignments.push(value);
        originalDesc?.set?.call(this, value);
        if (value === "") {
          this.dispatchEvent(new Event("error"));
        }
      },
    });

    rerender(
      <CameraFeedCard
        camera={{ ...cam, connectivity: "OFFLINE" }}
        slots={SAMPLE_SLOTS.items}
        noParkingZones={SAMPLE_NO_PARKING_ZONES.items}
      />,
    );

    expect(srcAssignments).toContain("");
    expect(img.getAttribute("src")).toBeNull();
    expect(
      screen.queryByText("Không thể tải hình ảnh trực tiếp"),
    ).not.toBeInTheDocument();

    rerender(
      <CameraFeedCard
        camera={cam}
        slots={SAMPLE_SLOTS.items}
        noParkingZones={SAMPLE_NO_PARKING_ZONES.items}
      />,
    );
    expect(
      screen.queryByText("Không thể tải hình ảnh trực tiếp"),
    ).not.toBeInTheDocument();
  });

  it("collapses alerts panel when empty, supports manual toggle, focuses 1 camera without duplicate MJPEG, and persists label toggle", async () => {
    const user = userEvent.setup();
    render(<LiveMonitorPage onNavigate={vi.fn()} />);

    const cameraCard = await screen.findByTestId("camera-card-cam-1");
    expect(screen.getByText("Vi phạm đang mở (0)")).toBeInTheDocument();
    expect(
      screen.queryByRole("complementary", { name: "Cảnh báo vi phạm đang mở" }),
    ).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Mở bảng" }));
    expect(
      screen.getByRole("complementary", { name: "Cảnh báo vi phạm đang mở" }),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Thu gọn" }));
    expect(
      screen.queryByRole("complementary", { name: "Cảnh báo vi phạm đang mở" }),
    ).not.toBeInTheDocument();

    expect(screen.queryByText("Tỷ lệ lấp đầy")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("img", { name: /Phân bổ ô đỗ/ }),
    ).not.toBeInTheDocument();
    expect(within(screen.getByTestId("kpi-occupied")).getByText("33%")).toBeInTheDocument();

    const focusBtn = within(cameraCard).getByRole("button", {
      name: "Phóng to khung camera",
    });
    await user.click(focusBtn);
    expect(cameraCard).toHaveClass("camera-card--focused");
    expect(screen.getAllByAltText("Luồng camera trực tiếp Camera Cổng A")).toHaveLength(1);
    await user.click(
      within(cameraCard).getByRole("button", { name: "Thu gọn khung camera" }),
    );
    expect(cameraCard).not.toHaveClass("camera-card--focused");

    await user.click(within(cameraCard).getByRole("button", { name: "Ẩn nhãn" }));
    expect(
      window.localStorage.getItem("smart-parking-camera-labels:cam-1"),
    ).toBe("false");

    const slotPoly = screen
      .getByTestId("slot-overlay-z-1")
      .querySelectorAll("polygon")[1];
    expect(slotPoly).toBeDefined();
    if (slotPoly) {
      expect(slotPoly).toHaveClass("polygon-overlay__interactive");
      await user.hover(slotPoly);
      expect(await screen.findByTestId("polygon-datatip")).toHaveTextContent(
        "✓ A-01 · Trống · 92%",
      );
      await user.unhover(slotPoly);
      expect(screen.queryByTestId("polygon-datatip")).not.toBeInTheDocument();
    }
  });

  it("lists only ONLINE EMPTY slots in Available Slots Strip, supports bidirectional spotlight even when labels are hidden, and exits on Escape", async () => {
    const user = userEvent.setup();
    const multiCameras: CameraListResponse = {
      items: [
        ...SAMPLE_CAMERAS.items,
        {
          camera_id: "cam-offline",
          lot_id: "default-lot",
          name: "Camera Cổng B",
          source_type: "RTSP",
          source_uri_masked: "rtsp://***@192.168.1.11/stream",
          loop_enabled: false,
          enabled: true,
          connectivity: "OFFLINE",
          last_frame_at: null,
          last_heartbeat_at: null,
          last_error_message: "Timeout",
          created_at: "2026-12-24T09:00:00Z",
          updated_at: "2026-12-24T10:00:00Z",
        },
      ],
    };
    const multiSlots: LotSlotsResponse = {
      ...SAMPLE_SLOTS,
      items: [
        ...SAMPLE_SLOTS.items,
        {
          zone_id: "z-offline-empty",
          camera_id: "cam-offline",
          label: "B-01",
          polygon: [
            [0.1, 0.1],
            [0.3, 0.1],
            [0.3, 0.4],
            [0.1, 0.4],
          ],
          status: "EMPTY",
          confidence: 0.9,
          camera_connectivity: "OFFLINE",
          updated_at: "2026-12-24T10:00:00Z",
        },
      ],
    };

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/summary")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_SUMMARY));
        }
        if (url.includes("/slots")) {
          return Promise.resolve(makeJsonResponse(multiSlots));
        }
        if (url.includes("/zones")) {
          return Promise.resolve(
            makeJsonResponse(
              url.includes("/cameras/cam-1/zones")
                ? SAMPLE_NO_PARKING_ZONES
                : { items: [] },
            ),
          );
        }
        if (url.includes("/cameras")) {
          return Promise.resolve(makeJsonResponse(multiCameras));
        }
        if (url.includes("/violations")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_VIOLATIONS));
        }
        return Promise.resolve(new Response("Not Found", { status: 404 }));
      }),
    );

    render(<LiveMonitorPage onNavigate={vi.fn()} />);

    const strip = await screen.findByTestId("available-slots-strip");
    const chipA01 = within(strip).getByTestId("empty-slot-chip-z-1");
    expect(chipA01).toHaveTextContent("Camera Cổng A · A-01");
    expect(
      within(strip).queryByTestId("empty-slot-chip-z-offline-empty"),
    ).not.toBeInTheDocument();

    // Hide labels on Camera Cổng A first
    const camACard = screen.getByTestId("camera-card-cam-1");
    await user.click(within(camACard).getByRole("button", { name: "Ẩn nhãn" }));
    expect(
      within(screen.getByTestId("slot-overlay-z-1")).queryByText("✓ A-01"),
    ).not.toBeInTheDocument();

    // Click chip -> activates spotlight, dims others (including other cameras), and forces label visible
    await user.click(chipA01);
    expect(chipA01).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("slot-overlay-z-1")).toHaveAttribute(
      "data-spotlight",
      "true",
    );
    expect(screen.getByTestId("slot-overlay-z-2")).toHaveAttribute(
      "data-dimmed",
      "true",
    );
    expect(screen.getByTestId("slot-overlay-z-offline-empty")).toHaveAttribute(
      "data-dimmed",
      "true",
    );
    expect(
      within(screen.getByTestId("slot-overlay-z-1")).getByText("✓ A-01"),
    ).toBeInTheDocument();

    // Escape exits spotlight cleanly
    await user.keyboard("{Escape}");
    expect(chipA01).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByTestId("slot-overlay-z-1")).not.toHaveAttribute(
      "data-spotlight",
    );
    expect(screen.getByTestId("slot-overlay-z-2")).not.toHaveAttribute(
      "data-dimmed",
    );
  });

  it("toggles status highlight filter when clicking KPI Trống card", async () => {
    const user = userEvent.setup();
    render(<LiveMonitorPage onNavigate={vi.fn()} />);

    const kpiEmpty = await screen.findByTestId("kpi-empty");
    expect(kpiEmpty).toHaveAttribute("aria-pressed", "false");

    await user.click(kpiEmpty);
    expect(kpiEmpty).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("slot-overlay-z-1")).not.toHaveAttribute(
      "data-dimmed",
    );
    expect(screen.getByTestId("slot-overlay-z-2")).toHaveAttribute(
      "data-dimmed",
      "true",
    );
    expect(screen.getByTestId("slot-overlay-z-3")).toHaveAttribute(
      "data-dimmed",
      "true",
    );

    await user.click(kpiEmpty);
    expect(kpiEmpty).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByTestId("slot-overlay-z-2")).not.toHaveAttribute(
      "data-dimmed",
    );
  });

  it("disconnects MJPEG stream when document is hidden and reconnects when visible again", () => {
    const cam = SAMPLE_CAMERAS.items[0];
    if (!cam) {
      throw new Error("Missing sample camera");
    }

    let currentVisibility: DocumentVisibilityState = "visible";
    const originalDescriptor = Object.getOwnPropertyDescriptor(
      Document.prototype,
      "visibilityState",
    );
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => currentVisibility,
    });

    try {
      render(
        <CameraFeedCard
          camera={cam}
          slots={SAMPLE_SLOTS.items}
          noParkingZones={SAMPLE_NO_PARKING_ZONES.items}
        />,
      );

      const img = screen.getByAltText(
        "Luồng camera trực tiếp Camera Cổng A",
      ) as HTMLImageElement;
      expect(img.getAttribute("src")).toBe("/api/v1/cameras/cam-1/stream");
      expect(img.getAttribute("decoding")).toBe("async");

      currentVisibility = "hidden";
      act(() => {
        document.dispatchEvent(new Event("visibilitychange"));
      });

      expect(img.getAttribute("src")).toBeNull();
      expect(
        screen.queryByAltText("Luồng camera trực tiếp Camera Cổng A"),
      ).not.toBeInTheDocument();
      expect(
        screen.queryByText("Không thể tải hình ảnh trực tiếp"),
      ).not.toBeInTheDocument();

      currentVisibility = "visible";
      act(() => {
        document.dispatchEvent(new Event("visibilitychange"));
      });

      const reconnectedImg = screen.getByAltText(
        "Luồng camera trực tiếp Camera Cổng A",
      ) as HTMLImageElement;
      expect(reconnectedImg.getAttribute("src")).toBe(
        "/api/v1/cameras/cam-1/stream",
      );
      expect(
        screen.queryByText("Không thể tải hình ảnh trực tiếp"),
      ).not.toBeInTheDocument();
    } finally {
      if (originalDescriptor) {
        Object.defineProperty(
          document,
          "visibilityState",
          originalDescriptor,
        );
      } else {
        delete (document as unknown as Record<string, unknown>)
          .visibilityState;
      }
    }
  });
});
