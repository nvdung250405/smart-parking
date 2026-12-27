import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  CameraListResponse,
  ErrorResponse,
  ViolationListResponse,
  ViolationResponse,
} from "../../src/api/types";
import { ViolationsPage } from "../../src/features/violations/ViolationsPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeCameraList(): CameraListResponse {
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
        last_frame_at: "2026-05-01T10:00:00Z",
        last_heartbeat_at: "2026-05-01T10:00:00Z",
        last_error_message: null,
        created_at: "2026-05-01T08:00:00Z",
        updated_at: "2026-05-01T10:00:00Z",
      },
    ],
  };
}

function makeViolation(
  overrides: Partial<ViolationResponse> = {},
): ViolationResponse {
  return {
    violation_id: "vio-1",
    camera_id: "cam-1",
    zone_id: "zone-np-1",
    camera_name_snapshot: "Cổng A",
    zone_label_snapshot: "NP-01",
    started_at: "2026-05-01T09:00:00Z",
    detected_at: "2026-05-01T09:00:15Z",
    ended_at: "2026-05-01T09:05:00Z",
    termination_reason: "VEHICLE_LEFT",
    duration_sec: 300,
    status: "OPEN",
    acknowledged_at: null,
    resolved_at: null,
    snapshot: {
      snapshot_id: "snap-1",
      captured_at: "2026-05-01T09:00:15Z",
      anonymized: true,
      expires_at: "2026-05-15T09:00:15Z",
      storage_status: "ACTIVE",
      image_url: "/api/v1/snapshots/snap-1/image",
      deleted_at: null,
    },
    ...overrides,
  };
}

describe("ViolationsPage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    if (!("createObjectURL" in URL)) {
      Object.defineProperty(URL, "createObjectURL", {
        writable: true,
        value: vi.fn(() => "blob:mock-evidence"),
      });
    } else {
      vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:mock-evidence");
    }
    if (!("revokeObjectURL" in URL)) {
      Object.defineProperty(URL, "revokeObjectURL", {
        writable: true,
        value: vi.fn(),
      });
    } else {
      vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    }
  });

  it("displays list, loads next page via cursor pagination, and transitions OPEN to ACKNOWLEDGED", async () => {
    const user = userEvent.setup();
    const firstViolation = makeViolation({
      violation_id: "vio-1",
      zone_label_snapshot: "NP-01",
      status: "OPEN",
    });
    const secondViolation = makeViolation({
      violation_id: "vio-2",
      zone_label_snapshot: "NP-02",
      termination_reason: "CAMERA_OFFLINE",
      status: "OPEN",
      snapshot: null,
    });
    const acknowledgedViolation: ViolationResponse = {
      ...firstViolation,
      status: "ACKNOWLEDGED",
      acknowledged_at: "2026-05-01T10:10:00Z",
    };

    const requestedUrls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      requestedUrls.push(`${method} ${url}`);

      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameraList());
      }
      if (
        method === "GET" &&
        url.startsWith("/api/v1/violations?") &&
        !url.includes("cursor=")
      ) {
        const body: ViolationListResponse = {
          items: [firstViolation],
          pagination: {
            limit: 20,
            next_cursor: "cursor-page-2",
            has_more: true,
          },
        };
        return jsonResponse(body);
      }
      if (method === "GET" && url.includes("cursor=cursor-page-2")) {
        const body: ViolationListResponse = {
          items: [secondViolation],
          pagination: {
            limit: 20,
            next_cursor: null,
            has_more: false,
          },
        };
        return jsonResponse(body);
      }
      if (method === "GET" && url === "/api/v1/snapshots/snap-1/image") {
        return new Response(new Uint8Array([1, 2, 3]), {
          status: 200,
          headers: { "Content-Type": "image/jpeg" },
        });
      }
      if (method === "PATCH" && url === "/api/v1/violations/vio-1") {
        return jsonResponse(acknowledgedViolation);
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<ViolationsPage />);

    expect(await screen.findByText("NP-01")).toBeInTheDocument();
    expect(screen.getByText("Xe rời vùng")).toBeInTheDocument();
    expect(screen.queryByText("NP-02")).not.toBeInTheDocument();

    const loadMoreBtn = screen.getByRole("button", { name: "Tải thêm" });
    await user.click(loadMoreBtn);

    expect(await screen.findByText("NP-02")).toBeInTheDocument();
    expect(screen.getByText("Mất tín hiệu camera")).toBeInTheDocument();
    expect(
      requestedUrls.some((entry) => entry.includes("cursor=cursor-page-2")),
    ).toBe(true);
    expect(
      screen.queryByRole("button", { name: "Tải thêm" }),
    ).not.toBeInTheDocument();

    const np1Row = screen.getByText("NP-01").closest("tr");
    expect(np1Row).not.toBeNull();
    await user.click(
      within(np1Row as HTMLTableRowElement).getByRole("button", {
        name: "Xem chi tiết",
      }),
    );

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("vio-1")).toBeInTheDocument();
    expect(
      await within(dialog).findByText(
        "Khung nét đứt vàng: vùng cấm · Khung nét liền đỏ: xe gây vi phạm",
      ),
    ).toBeInTheDocument();

    const ackButton = within(dialog).getByRole("button", {
      name: "Xác nhận đã thấy",
    });
    await user.click(ackButton);

    await waitFor(() => {
      expect(
        requestedUrls.includes("PATCH /api/v1/violations/vio-1"),
      ).toBe(true);
    });
    expect(await within(dialog).findByText("Đã xác nhận")).toBeInTheDocument();
    expect(
      within(np1Row as HTMLTableRowElement).getByText("Đã xác nhận"),
    ).toBeInTheDocument();
  });

  it("handles 410 SNAPSHOT_EXPIRED_TTL while keeping violation metadata intact", async () => {
    const user = userEvent.setup();
    const violation = makeViolation({
      violation_id: "vio-ttl",
      camera_name_snapshot: "Cổng B",
      zone_label_snapshot: "NP-TTL",
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameraList());
      }
      if (method === "GET" && url.startsWith("/api/v1/violations?")) {
        return jsonResponse({
          items: [violation],
          pagination: { limit: 20, next_cursor: null, has_more: false },
        } satisfies ViolationListResponse);
      }
      if (method === "GET" && url === "/api/v1/snapshots/snap-1/image") {
        const err: ErrorResponse = {
          error_code: "SNAPSHOT_EXPIRED_TTL",
          message: "Snapshot expired due to TTL",
          details: [],
          request_id: "req-ttl",
        };
        return jsonResponse(err, 410);
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<ViolationsPage />);

    expect(await screen.findByText("NP-TTL")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Xem chi tiết" }));

    const dialog = await screen.findByRole("dialog");
    const ttlNotice = await within(dialog).findByText(
      "Ảnh bằng chứng đã tự động xóa do hết thời hạn lưu trữ",
    );
    expect(ttlNotice).toBeInTheDocument();
    expect(ttlNotice).toHaveAttribute("title", "Đã hết thời hạn lưu trữ (TTL)");
    expect(within(dialog).getByText("Cổng B")).toBeInTheDocument();
    expect(within(dialog).getByText("NP-TTL")).toBeInTheDocument();
    expect(within(dialog).getByText("vio-ttl")).toBeInTheDocument();
    expect(within(dialog).getByText("Xe rời vùng")).toBeInTheDocument();
  });

  it("handles 410 SNAPSHOT_EVICTED_QUOTA while keeping violation metadata intact", async () => {
    const user = userEvent.setup();
    const violation = makeViolation({
      violation_id: "vio-quota",
      camera_name_snapshot: "Cổng C",
      zone_label_snapshot: "NP-FIFO",
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameraList());
      }
      if (method === "GET" && url.startsWith("/api/v1/violations?")) {
        return jsonResponse({
          items: [violation],
          pagination: { limit: 20, next_cursor: null, has_more: false },
        } satisfies ViolationListResponse);
      }
      if (method === "GET" && url === "/api/v1/snapshots/snap-1/image") {
        const err: ErrorResponse = {
          error_code: "SNAPSHOT_EVICTED_QUOTA",
          message: "Snapshot evicted due to disk quota",
          details: [],
          request_id: "req-quota",
        };
        return jsonResponse(err, 410);
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<ViolationsPage />);

    expect(await screen.findByText("NP-FIFO")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Xem chi tiết" }));

    const dialog = await screen.findByRole("dialog");
    const quotaNotice = await within(dialog).findByText(
      "Ảnh bằng chứng cũ đã được xóa tự động do đầy dung lượng lưu trữ",
    );
    expect(quotaNotice).toBeInTheDocument();
    expect(quotaNotice).toHaveAttribute(
      "title",
      "Đã thu hồi theo cơ chế FIFO",
    );
    expect(within(dialog).getByText("Cổng C")).toBeInTheDocument();
    expect(within(dialog).getByText("NP-FIFO")).toBeInTheDocument();
    expect(within(dialog).getByText("vio-quota")).toBeInTheDocument();
    expect(within(dialog).getByText("Xe rời vùng")).toBeInTheDocument();
  });

  it("shows inline validation warning and skips GET /api/v1/violations when from > to", async () => {
    let violationFetchCount = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameraList());
      }
      if (method === "GET" && url.startsWith("/api/v1/violations")) {
        violationFetchCount += 1;
        return jsonResponse({
          items: [makeViolation()],
          pagination: { limit: 20, next_cursor: null, has_more: false },
        } satisfies ViolationListResponse);
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<ViolationsPage />);
    expect(await screen.findByText("NP-01")).toBeInTheDocument();

    const fromInput = screen.getByLabelText("Từ thời điểm");
    const toInput = screen.getByLabelText("Đến thời điểm");

    fireEvent.change(toInput, { target: { value: "2026-05-01T10:00" } });
    await waitFor(() => {
      expect(violationFetchCount).toBe(2);
    });

    fireEvent.change(fromInput, { target: { value: "2026-05-02T10:00" } });

    expect(
      await screen.findByText(/Khoảng thời gian không hợp lệ/),
    ).toBeInTheDocument();
    expect(fromInput).toHaveAttribute("aria-invalid", "true");
    expect(toInput).toHaveAttribute("aria-invalid", "true");
    expect(violationFetchCount).toBe(2);

    const historySection = screen.getByRole("region", {
      name: "Lịch sử vi phạm",
    });
    expect(historySection).toHaveClass("violations-table--stale");
    expect(historySection).toHaveAttribute("aria-disabled", "true");
    expect(historySection).toHaveAttribute("inert");
  });

  it("renders modal dialog with tabIndex=-1 and keeps loading evidence inside evidence-box__frame", async () => {
    const user = userEvent.setup();
    let resolveImage: (res: Response) => void = () => {};
    const imagePromise = new Promise<Response>((resolve) => {
      resolveImage = resolve;
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameraList());
      }
      if (method === "GET" && url.startsWith("/api/v1/violations?")) {
        return jsonResponse({
          items: [makeViolation()],
          pagination: { limit: 20, next_cursor: null, has_more: false },
        } satisfies ViolationListResponse);
      }
      if (method === "GET" && url === "/api/v1/snapshots/snap-1/image") {
        return imagePromise;
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<ViolationsPage />);
    expect(await screen.findByText("NP-01")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Xem chi tiết" }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveAttribute("tabindex", "-1");

    const loadingStatus = within(dialog).getByRole("status");
    expect(loadingStatus).toHaveClass("evidence-box__frame");
    expect(loadingStatus).toHaveClass("evidence-box__frame--loading");
    expect(
      within(loadingStatus).getByText("Đang tải ảnh bằng chứng…"),
    ).toBeInTheDocument();

    resolveImage(
      new Response(new Uint8Array([1, 2, 3]), {
        status: 200,
        headers: { "Content-Type": "image/jpeg" },
      }),
    );

    expect(
      await within(dialog).findByText(
        "Khung nét đứt vàng: vùng cấm · Khung nét liền đỏ: xe gây vi phạm",
      ),
    ).toBeInTheDocument();
  });

  it("does not re-fetch evidence JPEG when violation status changes from OPEN to ACKNOWLEDGED", async () => {
    const user = userEvent.setup();
    const initialViolation = makeViolation({
      violation_id: "vio-norefetch",
      status: "OPEN",
    });
    let imageFetchCount = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameraList());
      }
      if (method === "GET" && url.startsWith("/api/v1/violations?")) {
        return jsonResponse({
          items: [initialViolation],
          pagination: { limit: 20, next_cursor: null, has_more: false },
        } satisfies ViolationListResponse);
      }
      if (method === "GET" && url === "/api/v1/snapshots/snap-1/image") {
        imageFetchCount += 1;
        return new Response(new Uint8Array([1, 2, 3]), {
          status: 200,
          headers: { "Content-Type": "image/jpeg" },
        });
      }
      if (method === "PATCH" && url === "/api/v1/violations/vio-norefetch") {
        return jsonResponse({
          ...initialViolation,
          status: "ACKNOWLEDGED",
          acknowledged_at: "2026-05-01T10:15:00Z",
          snapshot: initialViolation.snapshot
            ? { ...initialViolation.snapshot }
            : null,
        } satisfies ViolationResponse);
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<ViolationsPage />);
    expect(await screen.findByText("NP-01")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Xem chi tiết" }));
    const dialog = await screen.findByRole("dialog");

    expect(
      await within(dialog).findByText(
        "Khung nét đứt vàng: vùng cấm · Khung nét liền đỏ: xe gây vi phạm",
      ),
    ).toBeInTheDocument();
    expect(imageFetchCount).toBe(1);

    await user.click(
      within(dialog).getByRole("button", { name: "Xác nhận đã thấy" }),
    );
    expect(await within(dialog).findByText("Đã xác nhận")).toBeInTheDocument();
    expect(imageFetchCount).toBe(1);
  });

  it("shows Thử lại ảnh button on evidence fetch failure and retries on click", async () => {
    const user = userEvent.setup();
    let imageAttempts = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameraList());
      }
      if (method === "GET" && url.startsWith("/api/v1/violations?")) {
        return jsonResponse({
          items: [makeViolation()],
          pagination: { limit: 20, next_cursor: null, has_more: false },
        } satisfies ViolationListResponse);
      }
      if (method === "GET" && url === "/api/v1/snapshots/snap-1/image") {
        imageAttempts += 1;
        if (imageAttempts === 1) {
          return jsonResponse(
            {
              error_code: "INTERNAL_ERROR",
              message: "Tạm thời không đọc được ảnh bằng chứng.",
              details: [],
              request_id: "req-img-err",
            } satisfies ErrorResponse,
            500,
          );
        }
        return new Response(new Uint8Array([1, 2, 3]), {
          status: 200,
          headers: { "Content-Type": "image/jpeg" },
        });
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<ViolationsPage />);
    expect(await screen.findByText("NP-01")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Xem chi tiết" }));
    const dialog = await screen.findByRole("dialog");

    const retryImageBtn = await within(dialog).findByRole("button", {
      name: "Thử lại ảnh",
    });
    expect(imageAttempts).toBe(1);

    await user.click(retryImageBtn);

    expect(
      await within(dialog).findByText(
        "Khung nét đứt vàng: vùng cấm · Khung nét liền đỏ: xe gây vi phạm",
      ),
    ).toBeInTheDocument();
    expect(imageAttempts).toBe(2);
  });

  it("shows single synced conflict banner without duplicate resolved banner on 409 INVALID_STATUS_TRANSITION", async () => {
    const user = userEvent.setup();
    const openViolation = makeViolation({
      violation_id: "vio-409",
      status: "OPEN",
      snapshot: null,
    });
    const resolvedViolation: ViolationResponse = {
      ...openViolation,
      status: "RESOLVED",
      resolved_at: "2026-05-01T10:20:00Z",
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameraList());
      }
      if (method === "GET" && url.startsWith("/api/v1/violations?")) {
        return jsonResponse({
          items: [openViolation],
          pagination: { limit: 20, next_cursor: null, has_more: false },
        } satisfies ViolationListResponse);
      }
      if (method === "PATCH" && url === "/api/v1/violations/vio-409") {
        return jsonResponse(
          {
            error_code: "INVALID_STATUS_TRANSITION",
            message: "Violation is already RESOLVED",
            details: [],
            request_id: "req-409",
          } satisfies ErrorResponse,
          409,
        );
      }
      if (method === "GET" && url === "/api/v1/violations/vio-409") {
        return jsonResponse(resolvedViolation);
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<ViolationsPage />);
    expect(await screen.findByText("NP-01")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Xem chi tiết" }));
    const dialog = await screen.findByRole("dialog");

    await user.click(
      within(dialog).getByRole("button", { name: "Xác nhận đã thấy" }),
    );

    expect(
      await within(dialog).findByText(
        "Trạng thái vi phạm đã được cập nhật từ phiên khác và vừa được đồng bộ lại.",
      ),
    ).toBeInTheDocument();
    expect(
      within(dialog).queryByText("Vi phạm đã được đóng."),
    ).not.toBeInTheDocument();
  });

  it("focuses header close button on open and requires ConfirmDialog before PATCH RESOLVED", async () => {
    const user = userEvent.setup();
    const initialViolation = makeViolation({
      violation_id: "vio-resolve-confirm",
      status: "OPEN",
      snapshot: null,
    });
    const resolvedViolation: ViolationResponse = {
      ...initialViolation,
      status: "RESOLVED",
      resolved_at: "2026-05-01T10:30:00Z",
    };
    const patchStatuses: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameraList());
      }
      if (method === "GET" && url.startsWith("/api/v1/violations?")) {
        return jsonResponse({
          items: [initialViolation],
          pagination: { limit: 20, next_cursor: null, has_more: false },
        } satisfies ViolationListResponse);
      }
      if (method === "PATCH" && url === "/api/v1/violations/vio-resolve-confirm") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { status: string };
        patchStatuses.push(body.status);
        return jsonResponse(resolvedViolation);
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<ViolationsPage />);
    expect(await screen.findByText("NP-01")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Xem chi tiết" }));
    const dialog = await screen.findByRole("dialog");

    const headerCloseBtn = within(dialog).getByRole("button", {
      name: "Đóng hộp thoại",
    });
    expect(headerCloseBtn).toHaveFocus();

    await user.click(
      within(dialog).getByRole("button", { name: "Đánh dấu đã xử lý" }),
    );
    const confirmDialog = await screen.findByRole("alertdialog");
    expect(confirmDialog).toHaveTextContent(
      "Đánh dấu vi phạm này đã xử lý? Trạng thái đã xử lý không thể hoàn tác.",
    );
    expect(patchStatuses).toHaveLength(0);

    await user.click(within(confirmDialog).getByRole("button", { name: "Hủy" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(patchStatuses).toHaveLength(0);

    await user.click(
      within(dialog).getByRole("button", { name: "Đánh dấu đã xử lý" }),
    );
    const confirmDialog2 = await screen.findByRole("alertdialog");
    await user.click(
      within(confirmDialog2).getByRole("button", { name: "Đánh dấu đã xử lý" }),
    );

    await waitFor(() => {
      expect(patchStatuses).toEqual(["RESOLVED"]);
    });
    expect(
      await within(dialog).findByText("Vi phạm đã được đóng."),
    ).toBeInTheDocument();

    await user.click(
      within(dialog).getByRole("button", { name: "Đóng cửa sổ" }),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("supports quick filter chips, empty-state clear button, quick row acknowledge, and lightbox Escape isolation", async () => {
    const user = userEvent.setup();
    const openViolation = makeViolation({
      violation_id: "vio-quick",
      zone_label_snapshot: "NP-QUICK",
      status: "OPEN",
    });
    let currentItems: ViolationResponse[] = [openViolation];
    const requestedUrls: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      requestedUrls.push(`${method} ${url}`);

      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameraList());
      }
      if (method === "GET" && url.startsWith("/api/v1/violations?")) {
        if (url.includes("status=RESOLVED")) {
          return jsonResponse({
            items: [],
            pagination: { limit: 20, next_cursor: null, has_more: false },
          } satisfies ViolationListResponse);
        }
        return jsonResponse({
          items: currentItems,
          pagination: { limit: 20, next_cursor: null, has_more: false },
        } satisfies ViolationListResponse);
      }
      if (method === "GET" && url === "/api/v1/snapshots/snap-1/image") {
        return new Response(new Uint8Array([1, 2, 3]), {
          status: 200,
          headers: { "Content-Type": "image/jpeg" },
        });
      }
      if (method === "PATCH" && url === "/api/v1/violations/vio-quick") {
        const updated: ViolationResponse = {
          ...openViolation,
          status: "ACKNOWLEDGED",
          acknowledged_at: "2026-05-01T10:25:00Z",
        };
        currentItems = [updated];
        return jsonResponse(updated);
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<ViolationsPage />);
    expect(await screen.findByText("NP-QUICK")).toBeInTheDocument();

    const chipsGroup = screen.getByRole("group", {
      name: "Lọc nhanh theo trạng thái",
    });
    await user.click(within(chipsGroup).getByRole("button", { name: "Đã đóng" }));
    const emptyTitle = await screen.findByText("Không có vi phạm phù hợp");
    const emptyPanel = emptyTitle.closest("section") as HTMLElement;
    await user.click(
      within(emptyPanel).getByRole("button", { name: "Xóa bộ lọc" }),
    );
    expect(await screen.findByText("NP-QUICK")).toBeInTheDocument();

    const row = screen.getByText("NP-QUICK").closest("tr") as HTMLTableRowElement;
    await user.click(within(row).getByRole("button", { name: "Xem chi tiết" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Sao chép mã vi phạm" })).toBeInTheDocument();

    await user.click(await within(dialog).findByRole("button", { name: "Phóng to ảnh" }));
    const lightbox = await screen.findByTestId("evidence-lightbox");
    expect(lightbox).toBeInTheDocument();

    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByTestId("evidence-lightbox")).not.toBeInTheDocument();
    });
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Đóng cửa sổ" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    const quickRow = screen.getByText("NP-QUICK").closest("tr") as HTMLTableRowElement;
    await user.click(within(quickRow).getByRole("button", { name: "Xác nhận" }));
    await waitFor(() => {
      expect(within(quickRow).getByText("Đã xác nhận")).toBeInTheDocument();
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(requestedUrls).toContain("PATCH /api/v1/violations/vio-quick");
  });

  it("warns explicitly in ConfirmDialog when resolving an ongoing violation (ended_at === null) vs ended violation", async () => {
    const user = userEvent.setup();
    const ongoingViolation = makeViolation({
      violation_id: "vio-ongoing",
      zone_label_snapshot: "NP-LIVE",
      ended_at: null,
      termination_reason: null,
      status: "OPEN",
      snapshot: null,
    });
    const endedViolation = makeViolation({
      violation_id: "vio-ended",
      zone_label_snapshot: "NP-DONE",
      ended_at: "2026-05-01T09:05:00Z",
      termination_reason: "VEHICLE_LEFT",
      status: "ACKNOWLEDGED",
      acknowledged_at: "2026-05-01T09:02:00Z",
      snapshot: null,
    });

    const patchIds: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (method === "GET" && url.startsWith("/api/v1/cameras")) {
        return jsonResponse(makeCameraList());
      }
      if (method === "GET" && url.startsWith("/api/v1/violations?")) {
        return jsonResponse({
          items: [ongoingViolation, endedViolation],
          pagination: { limit: 20, next_cursor: null, has_more: false },
        } satisfies ViolationListResponse);
      }
      if (method === "PATCH" && url === "/api/v1/violations/vio-ongoing") {
        patchIds.push("vio-ongoing");
        return jsonResponse({
          ...ongoingViolation,
          status: "RESOLVED",
          resolved_at: "2026-05-01T09:10:00Z",
        } satisfies ViolationResponse);
      }
      throw new Error(`Unexpected request: ${method} ${url}`);
    });

    render(<ViolationsPage />);
    expect(await screen.findByText("NP-LIVE")).toBeInTheDocument();

    // 1) Ongoing violation (ended_at === null) shows vehicle-still-present warning
    const ongoingRow = screen.getByText("NP-LIVE").closest("tr") as HTMLTableRowElement;
    await user.click(within(ongoingRow).getByRole("button", { name: "Xem chi tiết" }));
    const ongoingDialog = await screen.findByRole("dialog");
    await user.click(
      within(ongoingDialog).getByRole("button", { name: "Đánh dấu đã xử lý" }),
    );

    const warningConfirm = await screen.findByRole("alertdialog");
    expect(
      within(warningConfirm).getByText(/Xe vẫn đang trong vùng cấm/),
    ).toBeInTheDocument();
    expect(
      within(warningConfirm).getByText(/không phát cảnh báo mới cho đợt dừng này/),
    ).toBeInTheDocument();

    await user.click(within(warningConfirm).getByRole("button", { name: "Hủy" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(patchIds).toEqual([]);

    await user.click(
      within(ongoingDialog).getByRole("button", { name: "Đánh dấu đã xử lý" }),
    );
    const warningConfirm2 = await screen.findByRole("alertdialog");
    await user.click(
      within(warningConfirm2).getByRole("button", { name: "Đánh dấu đã xử lý" }),
    );
    await waitFor(() => {
      expect(patchIds).toEqual(["vio-ongoing"]);
    });
    await user.click(
      within(ongoingDialog).getByRole("button", { name: "Đóng cửa sổ" }),
    );

    // 2) Ended violation (ended_at !== null) shows standard confirmation text
    const endedRow = screen.getByText("NP-DONE").closest("tr") as HTMLTableRowElement;
    await user.click(within(endedRow).getByRole("button", { name: "Xem chi tiết" }));
    const endedDialog = await screen.findByRole("dialog");
    await user.click(
      within(endedDialog).getByRole("button", { name: "Đánh dấu đã xử lý" }),
    );

    const standardConfirm = await screen.findByRole("alertdialog");
    expect(
      within(standardConfirm).getByText("Xác nhận đã xử lý vi phạm?"),
    ).toBeInTheDocument();
    expect(
      within(standardConfirm).queryByText(/Xe vẫn đang hiện diện trong vùng cấm/),
    ).not.toBeInTheDocument();
  });
});
