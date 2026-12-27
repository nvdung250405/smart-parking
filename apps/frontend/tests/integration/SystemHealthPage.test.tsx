import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  CameraListResponse,
  CameraResponse,
  CameraStatusLogListResponse,
  SystemHealthResponse,
  SystemSettingsResponse,
} from "../../src/api/types";
import { SystemHealthPage } from "../../src/features/system-health/SystemHealthPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeHealth(
  overrides: Partial<SystemHealthResponse> = {},
): SystemHealthResponse {
  return {
    worker_status: "READY",
    worker_pid: 4321,
    worker_rss_mb: 312.5,
    execution_provider: "CPU",
    snapshot_storage_used_mb: 120,
    snapshot_quota_mb: 500,
    config_version: 3,
    server_time: "2026-05-01T10:00:00Z",
    cameras: [
      {
        camera_id: "cam-1",
        name: "Cổng A",
        enabled: true,
        connectivity: "ONLINE",
        fps: 12.4,
        inference_ms: 48.2,
        last_frame_at: "2026-05-01T09:59:59Z",
        last_heartbeat_at: "2026-05-01T10:00:00Z",
        last_error_message: null,
      },
    ],
    ...overrides,
  };
}

function makeCameras(): CameraListResponse {
  return {
    items: [
      {
        camera_id: "cam-1",
        lot_id: "default-lot",
        name: "Cổng A",
        source_type: "RTSP",
        source_uri_masked: "rtsp://***@192.168.1.10/stream",
        loop_enabled: false,
        enabled: true,
        connectivity: "ONLINE",
        last_frame_at: "2026-05-01T09:59:59Z",
        last_heartbeat_at: "2026-05-01T10:00:00Z",
        last_error_message: null,
        created_at: "2026-05-01T08:00:00Z",
        updated_at: "2026-05-01T10:00:00Z",
      },
    ],
  };
}

function makeSettings(): SystemSettingsResponse {
  return {
    ttl_days: 14,
    debounce_occupied_sec: 2,
    debounce_empty_sec: 2,
    grace_period_sec: 3,
    default_violation_threshold_sec: 30,
    camera_offline_timeout_sec: 15,
    bottom_band_ratio: 0.25,
    snapshot_quota_mb: 500,
    worker_max_fps: null,
    config_version: 3,
    lan_readonly_enabled: false,
    updated_at: "2026-05-01T09:00:00Z",
  };
}

function makeLogs(): CameraStatusLogListResponse {
  return {
    items: [
      {
        log_id: 1,
        camera_id: "cam-1",
        event_type: "CONNECTIVITY_CHANGE",
        previous_connectivity: "OFFLINE",
        new_connectivity: "ONLINE",
        message: "Camera reconnected",
        occurred_at: "2026-05-01T09:59:00Z",
      },
    ],
    pagination: {
      limit: 20,
      next_cursor: null,
      has_more: false,
    },
  };
}

function mockDefaultApi(
  onRequest?: (
    method: string,
    url: string,
  ) => Response | Promise<Response> | undefined,
): void {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input.toString();
    const method = init?.method ?? "GET";

    const override = onRequest?.(method, url);
    if (override) {
      return override;
    }

    if (method === "GET" && url === "/api/v1/system/health") {
      return jsonResponse(makeHealth());
    }
    if (method === "GET" && url.startsWith("/api/v1/cameras")) {
      return jsonResponse(makeCameras());
    }
    if (method === "GET" && url === "/api/v1/system/settings") {
      return jsonResponse(makeSettings());
    }
    if (method === "GET" && url.startsWith("/api/v1/system/logs")) {
      return jsonResponse(makeLogs());
    }
    throw new Error(`Unexpected request: ${method} ${url}`);
  });
}

describe("SystemHealthPage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("displays plain-language CPU status, RAM usage, tooltips with technical details, and snapshot storage usage", async () => {
    const user = userEvent.setup();
    mockDefaultApi();

    render(<SystemHealthPage onNavigate={vi.fn()} />);

    expect(
      await screen.findByText("Đang xử lý bằng CPU"),
    ).toBeInTheDocument();
    const cpuBadge = screen.getByTitle("CPU-only");
    expect(cpuBadge).toHaveTextContent("Chạy bằng CPU");
    expect(screen.getByText("120 / 500 MB")).toBeInTheDocument();
    expect(screen.getByText("312.5 MB")).toBeInTheDocument();
    expect(screen.getByText("RAM bộ xử lý AI")).toBeInTheDocument();
    const ramCard = screen.getByTitle("RSS: 312.5 MB · PID: 4321");
    expect(ramCard).toHaveTextContent("312.5 MB");
    const versionChip = screen.getByText("Cấu hình #3");
    expect(versionChip).toHaveAttribute("title", "config_version v3");

    await user.click(screen.getByRole("tab", { name: /Nhật ký sự kiện/ }));

    const logsSection = screen.getByRole("region", {
      name: "Nhật ký hệ thống và camera",
    });
    const labelMatches = await within(logsSection).findAllByText("Đổi kết nối");
    expect(labelMatches.length).toBeGreaterThanOrEqual(2);
    expect(
      labelMatches.some((el) => el.getAttribute("title") === "CONNECTIVITY_CHANGE"),
    ).toBe(true);
  });

  it("opens ConfirmDialog before sending DELETE /api/v1/cameras/{id}", async () => {
    const user = userEvent.setup();
    const deleteCalls: string[] = [];

    mockDefaultApi((method, url) => {
      if (method === "DELETE" && url === "/api/v1/cameras/cam-1") {
        deleteCalls.push(`${method} ${url}`);
        return new Response(null, { status: 204 });
      }
      return undefined;
    });

    render(<SystemHealthPage onNavigate={vi.fn()} />);

    const cameraSection = await screen.findByRole("region", {
      name: "Quản lý camera",
    });
    const deleteBtn = await within(cameraSection).findByRole("button", {
      name: "Xóa",
    });
    await user.click(deleteBtn);

    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Cổng A");
    expect(dialog).toHaveTextContent("lịch sử vi phạm");
    expect(deleteCalls).toHaveLength(0);

    await user.click(
      within(dialog).getByRole("button", { name: "Xác nhận xóa" }),
    );

    await waitFor(() => {
      expect(deleteCalls).toEqual(["DELETE /api/v1/cameras/cam-1"]);
    });
  });

  it("validates ttl_days range 7-30 inline and blocks PATCH request", async () => {
    const user = userEvent.setup();
    const patchCalls: string[] = [];

    mockDefaultApi((method, url) => {
      if (method === "PATCH" && url === "/api/v1/system/settings") {
        patchCalls.push(`${method} ${url}`);
        return jsonResponse(makeSettings());
      }
      return undefined;
    });

    render(<SystemHealthPage onNavigate={vi.fn()} />);

    await user.click(screen.getByRole("tab", { name: /Cấu hình hệ thống/ }));

    const ttlInput = await screen.findByLabelText(
      /Thời gian lưu ảnh bằng chứng/,
    );
    const saveBtn = screen.getByRole("button", { name: "Lưu cấu hình" });

    await user.clear(ttlInput);
    await user.type(ttlInput, "3");
    await user.click(saveBtn);

    expect(
      await screen.findByText(
        /Thời gian lưu ảnh phải là số nguyên từ 7 đến 30 ngày/,
      ),
    ).toBeInTheDocument();
    expect(ttlInput).toHaveAttribute("aria-invalid", "true");
    expect(patchCalls).toHaveLength(0);

    await user.clear(ttlInput);
    await user.type(ttlInput, "45");
    await user.click(saveBtn);

    expect(
      await screen.findByText(
        /Thời gian lưu ảnh phải là số nguyên từ 7 đến 30 ngày/,
      ),
    ).toBeInTheDocument();
    expect(patchCalls).toHaveLength(0);
  });

  it("rejects decimal values for integer settings fields and blocks PATCH", async () => {
    const user = userEvent.setup();
    const patchCalls: string[] = [];

    mockDefaultApi((method, url) => {
      if (method === "PATCH" && url === "/api/v1/system/settings") {
        patchCalls.push(`${method} ${url}`);
        return jsonResponse(makeSettings());
      }
      return undefined;
    });

    render(<SystemHealthPage onNavigate={vi.fn()} />);

    await user.click(screen.getByRole("tab", { name: /Cấu hình hệ thống/ }));

    const debounceInput = await screen.findByLabelText(
      /Thời gian xác nhận xe đã đỗ/,
    );
    const saveBtn = screen.getByRole("button", { name: "Lưu cấu hình" });

    await user.clear(debounceInput);
    await user.type(debounceInput, "2.5");
    await user.click(saveBtn);

    expect(
      await screen.findByText(
        /Giá trị phải là số nguyên lớn hơn hoặc bằng 1 giây/,
      ),
    ).toBeInTheDocument();
    expect(debounceInput).toHaveAttribute("aria-invalid", "true");
    expect(debounceInput).toHaveAttribute(
      "aria-describedby",
      "setting-debounce-occupied-error setting-debounce-occupied-hint",
    );
    expect(patchCalls).toHaveLength(0);
  });

  it("clears the health polling interval timer on unmount", async () => {
    const setIntervalSpy = vi.spyOn(window, "setInterval");
    const clearIntervalSpy = vi.spyOn(window, "clearInterval");

    mockDefaultApi();

    const { unmount } = render(<SystemHealthPage onNavigate={vi.fn()} />);
    await screen.findByText("Đang xử lý bằng CPU");

    const healthCalls = setIntervalSpy.mock.calls
      .map((args, index) => ({
        delay: args[1],
        handle: setIntervalSpy.mock.results[index]?.value,
      }))
      .filter((entry) => entry.delay === 5000);

    expect(healthCalls).toHaveLength(1);
    const intervalHandle = healthCalls[0]?.handle;
    expect(intervalHandle).toBeDefined();

    unmount();

    expect(clearIntervalSpy).toHaveBeenCalledWith(intervalHandle);
  });

  it("pauses health polling when tab is hidden and resumes on visibilitychange to visible", async () => {
    const setIntervalSpy = vi.spyOn(window, "setInterval");
    let healthFetchCount = 0;

    mockDefaultApi((method, url) => {
      if (method === "GET" && url === "/api/v1/system/health") {
        healthFetchCount += 1;
        return jsonResponse(makeHealth());
      }
      return undefined;
    });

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
      render(<SystemHealthPage onNavigate={vi.fn()} />);
      await screen.findByText("Đang xử lý bằng CPU");
      expect(healthFetchCount).toBe(1);

      const healthIntervalCall = setIntervalSpy.mock.calls.find(
        (args) => args[1] === 5000,
      );
      expect(healthIntervalCall).toBeDefined();
      const pollCallback = healthIntervalCall?.[0] as () => void;

      currentVisibility = "hidden";
      act(() => {
        pollCallback();
      });
      expect(healthFetchCount).toBe(1);

      currentVisibility = "visible";
      act(() => {
        document.dispatchEvent(new Event("visibilitychange"));
      });
      await waitFor(() => {
        expect(healthFetchCount).toBe(2);
      });

      act(() => {
        pollCallback();
      });
      await waitFor(() => {
        expect(healthFetchCount).toBe(3);
      });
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

  it("links aria-describedby to hint elements for all numeric settings and locks Bật lại button while enabling", async () => {
    const user = userEvent.setup();
    let resolveEnable: (res: Response) => void = () => {};
    let enablePatchCount = 0;

    const firstCam = makeCameras().items[0];
    if (!firstCam) {
      throw new Error("Missing sample camera");
    }
    const disabledCam: CameraResponse = {
      ...firstCam,
      enabled: false,
      connectivity: "OFFLINE",
    };

    mockDefaultApi((method, url) => {
      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse({ items: [disabledCam] });
      }
      if (method === "PATCH" && url === "/api/v1/cameras/cam-1") {
        enablePatchCount += 1;
        return new Promise<Response>((resolve) => {
          resolveEnable = resolve;
        });
      }
      return undefined;
    });

    render(<SystemHealthPage onNavigate={vi.fn()} />);

    const enableBtn = await screen.findByRole("button", { name: "Bật lại" });
    await user.click(enableBtn);

    const busyBtn = await screen.findByRole("button", { name: "Đang bật…" });
    expect(busyBtn).toBeDisabled();
    expect(enablePatchCount).toBe(1);

    resolveEnable(
      jsonResponse({
        ...disabledCam,
        enabled: true,
        connectivity: "ONLINE",
      }),
    );

    expect(
      await screen.findByText(/Đã kích hoạt lại camera/),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /Cấu hình hệ thống/ }));

    const hintLinkedFields = [
      ["Thời gian xác nhận xe đã đỗ (giây)", "setting-debounce-occupied-hint"],
      ["Thời gian xác nhận ô đã trống (giây)", "setting-debounce-empty-hint"],
      ["Thời gian giữ đếm khi xe bị khuất (giây)", "setting-grace-period-hint"],
      [
        "Thời gian đỗ tối đa mặc định ở vùng cấm (giây)",
        "setting-default-violation-threshold-hint",
      ],
      [
        "Thời gian chờ trước khi báo mất tín hiệu (giây)",
        "setting-camera-offline-timeout-hint",
      ],
      ["Độ phủ tối thiểu để tính có xe", "setting-bottom-band-hint"],
      [
        "Giới hạn tốc độ xử lý mỗi camera (khung/giây)",
        "setting-worker-max-fps-hint",
      ],
      [
        "Cho phép các máy khác trong mạng nội bộ xem số chỗ trống",
        "setting-lan-readonly-hint",
      ],
    ] as const;

    for (const [label, hintId] of hintLinkedFields) {
      const input = await screen.findByLabelText(label);
      expect(input).toHaveAttribute("aria-describedby", hintId);
      expect(document.getElementById(hintId)).not.toBeNull();
    }
  });

  it("reports dirty state and guards unsaved camera form dismissal with ConfirmDialog", async () => {
    const user = userEvent.setup();
    const onDirtyChange = vi.fn();
    mockDefaultApi();

    render(
      <SystemHealthPage onNavigate={vi.fn()} onDirtyChange={onDirtyChange} />,
    );

    const addBtn = await screen.findByRole("button", { name: "Thêm camera" });

    // Clean form closes immediately without ConfirmDialog
    await user.click(addBtn);
    await user.click(screen.getByRole("button", { name: "Hủy" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("form", { name: "Thêm camera mới" }),
    ).not.toBeInTheDocument();

    // Dirty form prompts ConfirmDialog before discarding
    await user.click(addBtn);
    const nameInput = screen.getByLabelText("Tên camera");
    await user.type(nameInput, "Cổng phụ");

    await waitFor(() => {
      expect(onDirtyChange).toHaveBeenLastCalledWith(true);
    });

    await user.click(screen.getByRole("button", { name: "Hủy" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(
      within(dialog).getByText("Bỏ thông tin camera chưa lưu?"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("Cổng phụ")).toBeInTheDocument();

    await user.click(
      within(dialog).getByRole("button", { name: "Tiếp tục chỉnh sửa" }),
    );
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(
      screen.getByRole("form", { name: "Thêm camera mới" }),
    ).toBeInTheDocument();
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);

    await user.click(screen.getByRole("button", { name: "Hủy" }));
    const dialog2 = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog2).getByRole("button", { name: "Bỏ thay đổi" }),
    );
    await waitFor(() => {
      expect(
        screen.queryByRole("form", { name: "Thêm camera mới" }),
      ).not.toBeInTheDocument();
      expect(onDirtyChange).toHaveBeenLastCalledWith(false);
    });
  });

  it("requires source_uri when switching sourceType during edit and closes edit form if edited camera is deleted", async () => {
    const user = userEvent.setup();
    let patchCalls = 0;
    let deleted = false;

    mockDefaultApi((method, url) => {
      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(deleted ? { items: [] } : makeCameras());
      }
      if (method === "PATCH" && url === "/api/v1/cameras/cam-1") {
        patchCalls += 1;
        return jsonResponse(makeCameras().items[0]);
      }
      if (method === "DELETE" && url === "/api/v1/cameras/cam-1") {
        deleted = true;
        return new Response(null, { status: 204 });
      }
      return undefined;
    });

    render(<SystemHealthPage onNavigate={vi.fn()} />);

    const cameraSection = await screen.findByRole("region", {
      name: "Quản lý camera",
    });
    const editBtn = await within(cameraSection).findByRole("button", {
      name: "Sửa",
    });
    await user.click(editBtn);

    const editForm = within(cameraSection).getByRole("form", {
      name: "Chỉnh sửa camera",
    });
    const sourceTypeSelect = within(editForm).getByLabelText("Loại nguồn");
    await user.selectOptions(sourceTypeSelect, "VIDEO_FILE");

    await user.click(
      within(editForm).getByRole("button", { name: "Lưu thay đổi" }),
    );

    expect(
      await within(editForm).findByText(
        /Vui lòng nhập đường dẫn camera mới khi đổi loại nguồn/,
      ),
    ).toBeInTheDocument();
    expect(patchCalls).toBe(0);

    const deleteBtn = within(cameraSection).getByRole("button", {
      name: "Xóa",
    });
    await user.click(deleteBtn);

    const dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Xác nhận xóa" }),
    );

    await waitFor(() => {
      expect(
        within(cameraSection).queryByRole("form", { name: "Chỉnh sửa camera" }),
      ).not.toBeInTheDocument();
    });
  });

  it("preserves unsaved settings and dirty state across Radix Tabs switches and supports camera row zone deep-link", async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    const onDirtyChange = vi.fn();
    mockDefaultApi();

    render(
      <SystemHealthPage
        onNavigate={onNavigate}
        onDirtyChange={onDirtyChange}
      />,
    );

    const cameraSection = await screen.findByRole("region", {
      name: "Quản lý camera",
    });
    await user.click(
      await within(cameraSection).findByRole("button", {
        name: "Thiết kế vùng",
      }),
    );
    expect(onNavigate).toHaveBeenCalledWith("/zones?camera=cam-1");

    const settingsTab = screen.getByRole("tab", { name: /Cấu hình hệ thống/ });
    const overviewTab = screen.getByRole("tab", { name: /Tổng quan & Camera/ });
    const logsTab = screen.getByRole("tab", { name: /Nhật ký sự kiện/ });

    await user.click(settingsTab);
    const ttlInput = (await screen.findByLabelText(
      /Thời gian lưu ảnh bằng chứng/,
    )) as HTMLInputElement;
    await user.clear(ttlInput);
    await user.type(ttlInput, "21");

    await waitFor(() => {
      expect(onDirtyChange).toHaveBeenLastCalledWith(true);
      expect(
        within(settingsTab).getByLabelText("Có thay đổi chưa lưu"),
      ).toBeInTheDocument();
    });

    await user.click(overviewTab);
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);
    expect(
      within(settingsTab).getByLabelText("Có thay đổi chưa lưu"),
    ).toBeInTheDocument();

    await user.click(logsTab);
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);

    await user.click(settingsTab);
    expect(
      (
        screen.getByLabelText(
          /Thời gian lưu ảnh bằng chứng/,
        ) as HTMLInputElement
      ).value,
    ).toBe("21");
  });

  it("displays accurate execution provider labels for NONE and OPENVINO instead of GPU", async () => {
    mockDefaultApi((method, url) => {
      if (method === "GET" && url === "/api/v1/system/health") {
        return jsonResponse(
          makeHealth({
            worker_status: "NO_CAMERAS",
            execution_provider: "NONE",
            worker_pid: null,
            worker_rss_mb: null,
            cameras: [],
          }),
        );
      }
      return undefined;
    });

    const { unmount } = render(<SystemHealthPage onNavigate={vi.fn()} />);

    expect(await screen.findByText("Chưa chạy")).toBeInTheDocument();
    expect(screen.getByText("Bộ xử lý AI chưa hoạt động")).toBeInTheDocument();
    expect(screen.queryByText("Card đồ họa (GPU)")).not.toBeInTheDocument();
    unmount();

    mockDefaultApi((method, url) => {
      if (method === "GET" && url === "/api/v1/system/health") {
        return jsonResponse(
          makeHealth({
            execution_provider: "OPENVINO",
          }),
        );
      }
      return undefined;
    });

    render(<SystemHealthPage onNavigate={vi.fn()} />);
    const openvinoBadge = await screen.findByTitle("OpenVINO");
    expect(openvinoBadge).toHaveTextContent("Tăng tốc Intel");
    expect(
      screen.getByText("Đang tăng tốc xử lý (Intel OpenVINO)"),
    ).toBeInTheDocument();
    expect(screen.queryByText("Card đồ họa (GPU)")).not.toBeInTheDocument();
  });

  it("defers GET /api/v1/system/logs until user switches to Nhật ký sự kiện tab", async () => {
    const user = userEvent.setup();
    let logsFetchCount = 0;

    mockDefaultApi((method, url) => {
      if (method === "GET" && url.startsWith("/api/v1/system/logs")) {
        logsFetchCount += 1;
        return jsonResponse(makeLogs());
      }
      return undefined;
    });

    render(<SystemHealthPage onNavigate={vi.fn()} />);

    expect(
      await screen.findByText("Đang xử lý bằng CPU"),
    ).toBeInTheDocument();
    expect(logsFetchCount).toBe(0);

    await user.click(screen.getByRole("tab", { name: /Nhật ký sự kiện/ }));

    await waitFor(() => {
      expect(logsFetchCount).toBe(1);
    });
  });

  it("blocks VIDEO_FILE URI containing URL scheme (://) inline without sending POST", async () => {
    const user = userEvent.setup();
    let postCount = 0;

    mockDefaultApi((method, url) => {
      if (method === "POST" && url === "/api/v1/cameras") {
        postCount += 1;
        return jsonResponse(makeCameras().items[0], 201);
      }
      return undefined;
    });

    render(<SystemHealthPage onNavigate={vi.fn()} />);

    await user.click(
      await screen.findByRole("button", { name: "Thêm camera" }),
    );
    await user.type(screen.getByLabelText("Tên camera"), "Camera Demo");
    await user.selectOptions(
      screen.getByLabelText("Loại nguồn"),
      "VIDEO_FILE",
    );
    const uriInput = screen.getByLabelText(
      "Đường dẫn camera (RTSP) hoặc tệp video",
    );
    await user.type(uriInput, "file:///demo.mp4");
    await user.click(screen.getByRole("button", { name: "Tạo camera" }));

    expect(
      await screen.findByText(
        "Đường dẫn tệp video cục bộ không được chứa tiền tố URL (://).",
      ),
    ).toBeInTheDocument();
    expect(uriInput).toHaveAttribute("aria-invalid", "true");
    expect(postCount).toBe(0);
  });

  it("renders exactly 4 balanced KPI cards, promotes RSS when worker_pid is null, and shows camera error inline only when present", async () => {
    const user = userEvent.setup();
    const camerasWithError: CameraListResponse = {
      items: [
        makeCameras().items[0]!,
        {
          camera_id: "cam-2",
          lot_id: "default-lot",
          name: "Cổng B",
          source_type: "VIDEO_FILE",
          source_uri_masked:
            "D:\\workspace\\smart-parking\\data\\stage-b\\videos\\targu_mures_seq02.mp4",
          loop_enabled: true,
          enabled: true,
          connectivity: "OFFLINE",
          last_frame_at: null,
          last_heartbeat_at: null,
          last_error_message: "RTSP handshake timed out",
          created_at: "2026-05-01T08:00:00Z",
          updated_at: "2026-05-01T10:00:00Z",
        },
      ],
    };

    mockDefaultApi((method, url) => {
      if (method === "GET" && url === "/api/v1/system/health") {
        return jsonResponse(
          makeHealth({
            worker_pid: null,
            worker_rss_mb: 318.8,
          }),
        );
      }
      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(camerasWithError);
      }
      return undefined;
    });

    const { container } = render(<SystemHealthPage onNavigate={vi.fn()} />);

    const kpiSection = await screen.findByRole("region", {
      name: "Chỉ số sức khỏe hệ thống",
    });
    expect(within(kpiSection).getAllByRole("article")).toHaveLength(4);
    expect(within(kpiSection).getByText("318.8 MB")).toBeInTheDocument();
    expect(within(kpiSection).getByText("RAM bộ xử lý AI")).toBeInTheDocument();
    expect(
      within(kpiSection).getByTitle("RSS: 318.8 MB · PID: —"),
    ).toBeInTheDocument();

    const cameraSection = screen.getByRole("region", {
      name: "Quản lý camera",
    });
    const rows = within(cameraSection).getAllByRole("row");
    // 1 header row + 2 camera rows
    expect(rows).toHaveLength(3);
    expect(within(rows[0]!).getAllByRole("columnheader")).toHaveLength(6);

    // Row 1 (Cổng A): lastError === null -> no inline error element
    expect(rows[1]!.querySelector(".camera-error-inline")).toBeNull();

    // Row 2 (Cổng B): lastError !== null -> inline error rendered under source path
    const errorInline = rows[2]!.querySelector(".camera-error-inline");
    expect(errorInline).not.toBeNull();
    expect(errorInline).toHaveTextContent("RTSP handshake timed out");

    // Verify 4 titled sections in SettingsForm
    await user.click(screen.getByRole("tab", { name: /Cấu hình hệ thống/ }));
    const fieldsets = container.querySelectorAll("fieldset.settings-section");
    expect(fieldsets).toHaveLength(4);
    expect(
      screen.getByText("Nhận diện & Cảnh báo vi phạm"),
    ).toBeInTheDocument();
    expect(screen.getByText("Tốc độ xử lý AI")).toBeInTheDocument();
    expect(
      screen.getByText("Lưu trữ ảnh bằng chứng & Quyền riêng tư"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Chia sẻ trong mạng nội bộ (LAN)"),
    ).toBeInTheDocument();
  });

  it("requires ConfirmDialog before resetting dirty settings in SettingsForm", async () => {
    const user = userEvent.setup();
    const onDirtyChange = vi.fn();
    mockDefaultApi();

    render(
      <SystemHealthPage onNavigate={vi.fn()} onDirtyChange={onDirtyChange} />,
    );

    await user.click(
      await screen.findByRole("tab", { name: /Cấu hình hệ thống/ }),
    );

    const ttlInput = (await screen.findByLabelText(
      /Thời gian lưu ảnh bằng chứng/,
    )) as HTMLInputElement;
    const resetBtn = screen.getByRole("button", { name: "Khôi phục đã lưu" });
    expect(resetBtn).toBeDisabled();

    await user.clear(ttlInput);
    await user.type(ttlInput, "20");
    expect(ttlInput.value).toBe("20");
    expect(resetBtn).toBeEnabled();
    await waitFor(() => {
      expect(onDirtyChange).toHaveBeenLastCalledWith(true);
    });

    await user.click(resetBtn);
    const dialog = await screen.findByRole("alertdialog");
    expect(
      within(dialog).getByText("Khôi phục cấu hình đã lưu?"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("Cấu hình #3")).toBeInTheDocument();

    await user.click(
      within(dialog).getByRole("button", { name: "Giữ thay đổi" }),
    );
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(ttlInput.value).toBe("20");
    expect(resetBtn).toBeEnabled();

    await user.click(resetBtn);
    const dialog2 = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog2).getByRole("button", { name: "Khôi phục" }),
    );

    await waitFor(() => {
      expect(ttlInput.value).toBe("14");
      expect(resetBtn).toBeDisabled();
      expect(onDirtyChange).toHaveBeenLastCalledWith(false);
    });
  });

  it("disables browser autofill and spellcheck on sensitive camera source URI input", async () => {
    const user = userEvent.setup();
    mockDefaultApi();

    render(<SystemHealthPage onNavigate={vi.fn()} />);

    await user.click(
      await screen.findByRole("button", { name: "Thêm camera" }),
    );
    const uriInput = screen.getByLabelText(
      "Đường dẫn camera (RTSP) hoặc tệp video",
    );
    expect(uriInput).toHaveAttribute("autocomplete", "off");
    expect(uriInput).toHaveAttribute("autocorrect", "off");
    expect(uriInput).toHaveAttribute("autocapitalize", "none");
    expect(uriInput).toHaveAttribute("spellcheck", "false");
  });

  it("supports worker_max_fps presets, validates out-of-range values inline, and sends null for Auto mode", async () => {
    const user = userEvent.setup();
    const patchPayloads: Array<Record<string, unknown>> = [];
    let currentSettings: SystemSettingsResponse = makeSettings();

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (method === "GET" && url === "/api/v1/system/health") {
        return jsonResponse(makeHealth());
      }
      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameras());
      }
      if (method === "GET" && url === "/api/v1/system/settings") {
        return jsonResponse(currentSettings);
      }
      if (method === "PATCH" && url === "/api/v1/system/settings") {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<
          string,
          unknown
        >;
        patchPayloads.push(body);
        currentSettings = {
          ...currentSettings,
          worker_max_fps:
            body.worker_max_fps === undefined
              ? currentSettings.worker_max_fps
              : (body.worker_max_fps as number | null),
          config_version: currentSettings.config_version + 1,
        };
        return jsonResponse(currentSettings);
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<SystemHealthPage onNavigate={vi.fn()} />);
    await user.click(screen.getByRole("tab", { name: /Cấu hình hệ thống/ }));

    const fpsInput = (await screen.findByLabelText(
      "Giới hạn tốc độ xử lý mỗi camera (khung/giây)",
    )) as HTMLInputElement;
    const presetGroup = screen.getByRole("group", {
      name: "Chọn nhanh tốc độ xử lý",
    });
    const autoBtn = within(presetGroup).getByRole("button", {
      name: "Tự động",
    });
    const ecoBtn = within(presetGroup).getByRole("button", {
      name: "Tiết kiệm (1.0)",
    });
    const unlimitedBtn = within(presetGroup).getByRole("button", {
      name: "Không giới hạn",
    });
    const saveBtn = screen.getByRole("button", { name: "Lưu cấu hình" });

    // Initial state: null -> empty string -> Auto preset pressed
    expect(fpsInput.value).toBe("");
    expect(autoBtn).toHaveAttribute("aria-pressed", "true");

    // Out-of-range value (0.2) blocks PATCH inline
    await user.type(fpsInput, "0.2");
    await user.click(saveBtn);
    expect(
      await screen.findByText(
        /Để trống \(Tự động\), nhập 0 \(Không giới hạn\) hoặc số từ 0\.5 đến 30 khung\/giây\./,
      ),
    ).toBeInTheDocument();
    expect(fpsInput).toHaveAttribute("aria-invalid", "true");
    expect(patchPayloads).toHaveLength(0);

    // Preset "Tiết kiệm (1.0)" sets "1" and submits worker_max_fps: 1
    await user.click(ecoBtn);
    expect(fpsInput.value).toBe("1");
    expect(ecoBtn).toHaveAttribute("aria-pressed", "true");
    await user.click(saveBtn);
    await waitFor(() => {
      expect(patchPayloads).toHaveLength(1);
    });
    expect(patchPayloads[0]?.worker_max_fps).toBe(1);

    // Preset "Không giới hạn" sets "0" and submits worker_max_fps: 0
    await user.click(unlimitedBtn);
    expect(fpsInput.value).toBe("0");
    expect(unlimitedBtn).toHaveAttribute("aria-pressed", "true");
    await user.click(saveBtn);
    await waitFor(() => {
      expect(patchPayloads).toHaveLength(2);
    });
    expect(patchPayloads[1]?.worker_max_fps).toBe(0);

    // Preset "Tự động" clears to "" and submits worker_max_fps: null
    await user.click(autoBtn);
    expect(fpsInput.value).toBe("");
    expect(autoBtn).toHaveAttribute("aria-pressed", "true");
    await user.click(saveBtn);
    await waitFor(() => {
      expect(patchPayloads).toHaveLength(3);
    });
    expect(patchPayloads[2]?.worker_max_fps).toBeNull();
  });
});
