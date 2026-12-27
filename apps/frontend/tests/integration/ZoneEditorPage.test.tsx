import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CameraListResponse, ZoneListResponse } from "../../src/api/types";
import { ZoneEditorPage } from "../../src/features/zone-editor/ZoneEditorPage";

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
    {
      camera_id: "cam-2",
      lot_id: "default-lot",
      name: "Camera Cổng B",
      source_type: "RTSP",
      source_uri_masked: "rtsp://***@192.168.1.11/stream",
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

const CAM1_ZONES: ZoneListResponse = {
  items: [
    {
      zone_id: "z-1",
      camera_id: "cam-1",
      label: "A-01",
      zone_type: "PARKING_SLOT",
      polygon: [
        [0.1, 0.2],
        [0.3, 0.2],
        [0.3, 0.4],
        [0.1, 0.4],
      ],
      violation_threshold_sec: null,
      created_at: "2026-12-24T09:00:00Z",
      updated_at: "2026-12-24T09:00:00Z",
    },
    {
      zone_id: "z-2",
      camera_id: "cam-1",
      label: "NP-01",
      zone_type: "NO_PARKING",
      polygon: [
        [0.5, 0.5],
        [0.7, 0.5],
        [0.7, 0.7],
        [0.5, 0.7],
      ],
      violation_threshold_sec: 45,
      created_at: "2026-12-24T09:00:00Z",
      updated_at: "2026-12-24T09:00:00Z",
    },
  ],
};

const CAM2_ZONES: ZoneListResponse = {
  items: [
    {
      zone_id: "z-3",
      camera_id: "cam-2",
      label: "B-01",
      zone_type: "PARKING_SLOT",
      polygon: [
        [0.2, 0.2],
        [0.4, 0.2],
        [0.4, 0.4],
        [0.2, 0.4],
      ],
      violation_threshold_sec: null,
      created_at: "2026-12-24T09:00:00Z",
      updated_at: "2026-12-24T09:00:00Z",
    },
  ],
};

function makeJsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

async function waitForEditorReady(
  zonePattern: RegExp = /A-01/,
): Promise<HTMLElement> {
  const zoneButton = await screen.findByRole("button", { name: zonePattern });
  const reloadButton = await screen.findByRole("button", {
    name: "Tải lại ảnh",
  });
  await waitFor(() => {
    expect(reloadButton).toBeEnabled();
  });
  return zoneButton;
}

describe("ZoneEditorPage", () => {
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;

  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => "blob:mock-snapshot");
    URL.revokeObjectURL = vi.fn();

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/cameras/cam-1/zones")) {
          return Promise.resolve(makeJsonResponse(CAM1_ZONES));
        }
        if (url.includes("/cameras/cam-2/zones")) {
          return Promise.resolve(makeJsonResponse(CAM2_ZONES));
        }
        if (url.includes("/snapshot")) {
          return Promise.resolve(
            new Response(new Blob(["jpeg-bytes"], { type: "image/jpeg" }), {
              status: 200,
              headers: { "Content-Type": "image/jpeg" },
            }),
          );
        }
        if (url.includes("/cameras")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_CAMERAS));
        }
        return Promise.resolve(new Response("Not Found", { status: 404 }));
      }),
    );
  });

  afterEach(() => {
    cleanup();
    URL.createObjectURL = originalCreateObjectURL;
    URL.revokeObjectURL = originalRevokeObjectURL;
    vi.unstubAllGlobals();
  });

  it("zooms from 100% to 150% and resets back to 100%, and toggles SVG labels", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    await waitForEditorReady();
    expect(screen.getByText("100%")).toBeInTheDocument();

    const zoomInBtn = screen.getByRole("button", { name: "Phóng to ảnh" });
    const resetZoomBtn = screen.getByRole("button", { name: "Vừa khung" });
    expect(resetZoomBtn).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Kéo ảnh" })).not.toBeInTheDocument();

    fireEvent.click(zoomInBtn);
    expect(screen.getByText("150%")).toBeInTheDocument();
    expect(resetZoomBtn).toBeEnabled();
    expect(screen.getByRole("button", { name: "Kéo ảnh" })).toBeInTheDocument();

    fireEvent.click(resetZoomBtn);
    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(resetZoomBtn).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Kéo ảnh" })).not.toBeInTheDocument();

    const canvasZone = screen.getByTestId("canvas-zone-z-1");
    expect(within(canvasZone).getByText("A-01")).toBeInTheDocument();

    const toggleLabelsBtn = screen.getByRole("button", { name: "Ẩn nhãn" });
    fireEvent.click(toggleLabelsBtn);
    expect(within(canvasZone).queryByText("A-01")).not.toBeInTheDocument();

    const showLabelsBtn = screen.getByRole("button", { name: "Hiện nhãn" });
    fireEvent.click(showLabelsBtn);
    expect(within(canvasZone).getByText("A-01")).toBeInTheDocument();
  });

  it("nudges the whole polygon using arrow buttons", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    const zoneButton = await waitForEditorReady();
    fireEvent.click(zoneButton);

    const x1Input = screen.getByLabelText("Đỉnh 1 tọa độ x") as HTMLInputElement;
    const y1Input = screen.getByLabelText("Đỉnh 1 tọa độ y") as HTMLInputElement;
    const x2Input = screen.getByLabelText("Đỉnh 2 tọa độ x") as HTMLInputElement;
    expect(x1Input.value).toBe("0.1");
    expect(y1Input.value).toBe("0.2");
    expect(x2Input.value).toBe("0.3");

    fireEvent.click(screen.getByRole("button", { name: "Dịch cả vùng sang phải" }));
    expect(x1Input.value).toBe("0.11");
    expect(x2Input.value).toBe("0.31");

    fireEvent.click(screen.getByRole("button", { name: "Dịch cả vùng xuống dưới" }));
    expect(y1Input.value).toBe("0.21");

    fireEvent.click(screen.getByRole("button", { name: "Dịch cả vùng sang trái" }));
    expect(x1Input.value).toBe("0.1");

    fireEvent.click(screen.getByRole("button", { name: "Dịch cả vùng lên trên" }));
    expect(y1Input.value).toBe("0.2");
  });

  it("duplicates the selected zone into draw mode with offset coordinates and copy label", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    const zoneButton = await waitForEditorReady();
    fireEvent.click(zoneButton);

    const duplicateBtn = screen.getByRole("button", { name: "Nhân bản vùng" });
    fireEvent.click(duplicateBtn);

    expect(screen.getByRole("heading", { name: "Tạo vùng mới" })).toBeInTheDocument();

    const labelInput = screen.getByLabelText("Tên vùng") as HTMLInputElement;
    expect(labelInput.value).toBe("A-01 (bản sao)");

    const x1Input = screen.getByLabelText("Đỉnh 1 tọa độ x") as HTMLInputElement;
    const y1Input = screen.getByLabelText("Đỉnh 1 tọa độ y") as HTMLInputElement;
    expect(x1Input.value).toBe("0.13");
    expect(y1Input.value).toBe("0.23");
  });

  it("guards unsaved changes with ConfirmDialog when switching zones, clicking new zone, or changing camera", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    const zoneABtn = await waitForEditorReady();
    fireEvent.click(zoneABtn);

    const labelInput = screen.getByLabelText("Tên vùng") as HTMLInputElement;
    fireEvent.change(labelInput, { target: { value: "A-01-edited" } });
    expect(labelInput.value).toBe("A-01-edited");

    const zoneNPBtn = screen.getByRole("button", { name: /NP-01/ });
    fireEvent.click(zoneNPBtn);

    const dialog1 = screen.getByRole("alertdialog");
    expect(within(dialog1).getByText("Bỏ thay đổi chưa lưu?")).toBeInTheDocument();
    fireEvent.click(within(dialog1).getByRole("button", { name: "Tiếp tục chỉnh sửa" }));

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(labelInput.value).toBe("A-01-edited");

    fireEvent.click(zoneNPBtn);
    const dialog2 = screen.getByRole("alertdialog");
    fireEvent.click(within(dialog2).getByRole("button", { name: "Bỏ thay đổi" }));

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect((screen.getByLabelText("Tên vùng") as HTMLInputElement).value).toBe("NP-01");

    fireEvent.click(screen.getByRole("button", { name: "Dịch cả vùng sang phải" }));
    fireEvent.click(screen.getByRole("button", { name: "Vùng mới" }));

    const dialog3 = screen.getByRole("alertdialog");
    fireEvent.click(within(dialog3).getByRole("button", { name: "Bỏ thay đổi" }));
    expect(screen.getByRole("heading", { name: "Tạo vùng mới" })).toBeInTheDocument();
    expect((screen.getByLabelText("Tên vùng") as HTMLInputElement).value).toBe("");

    fireEvent.change(screen.getByLabelText("Tên vùng"), {
      target: { value: "Draft-Label" },
    });
    const cameraSelect = screen.getByLabelText("Camera đang chọn") as HTMLSelectElement;
    fireEvent.change(cameraSelect, { target: { value: "cam-2" } });

    const dialog4 = screen.getByRole("alertdialog");
    fireEvent.click(within(dialog4).getByRole("button", { name: "Tiếp tục chỉnh sửa" }));
    expect(cameraSelect.value).toBe("cam-1");
    expect((screen.getByLabelText("Tên vùng") as HTMLInputElement).value).toBe("Draft-Label");

    fireEvent.change(cameraSelect, { target: { value: "cam-2" } });
    const dialog5 = screen.getByRole("alertdialog");
    fireEvent.click(within(dialog5).getByRole("button", { name: "Bỏ thay đổi" }));

    await waitFor(() => {
      expect(cameraSelect.value).toBe("cam-2");
    });
    await waitForEditorReady(/B-01/);
  });

  it("guards Hủy chọn with ConfirmDialog when form is dirty", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    const zoneABtn = await waitForEditorReady();
    fireEvent.click(zoneABtn);

    const labelInput = screen.getByLabelText("Tên vùng") as HTMLInputElement;
    fireEvent.change(labelInput, { target: { value: "A-01-dirty" } });

    fireEvent.click(screen.getByRole("button", { name: "Hủy chọn" }));

    const dialog = screen.getByRole("alertdialog");
    expect(within(dialog).getByText("Bỏ thay đổi chưa lưu?")).toBeInTheDocument();

    fireEvent.click(
      within(dialog).getByRole("button", { name: "Tiếp tục chỉnh sửa" }),
    );
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(labelInput.value).toBe("A-01-dirty");

    fireEvent.click(screen.getByRole("button", { name: "Hủy chọn" }));
    const dialogConfirm = screen.getByRole("alertdialog");
    fireEvent.click(
      within(dialogConfirm).getByRole("button", { name: "Bỏ thay đổi" }),
    );

    expect(screen.getByRole("heading", { name: "Tạo vùng mới" })).toBeInTheDocument();
    expect((screen.getByLabelText("Tên vùng") as HTMLInputElement).value).toBe("");
  });

  it("resets zoom to 100% when switching camera while preserving zoom on snapshot reload", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    await waitForEditorReady();
    const zoomInBtn = screen.getByRole("button", { name: "Phóng to ảnh" });
    fireEvent.click(zoomInBtn);
    expect(screen.getByText("150%")).toBeInTheDocument();

    const reloadBtn = await screen.findByRole("button", {
      name: "Tải lại ảnh",
    });
    fireEvent.click(reloadBtn);
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Tải lại ảnh" }),
      ).toBeEnabled();
    });
    expect(screen.getByText("150%")).toBeInTheDocument();

    const cameraSelect = screen.getByLabelText("Camera đang chọn") as HTMLSelectElement;
    fireEvent.change(cameraSelect, { target: { value: "cam-2" } });

    await waitFor(() => {
      expect(cameraSelect.value).toBe("cam-2");
      expect(screen.getByText("100%")).toBeInTheDocument();
    });
    await waitForEditorReady(/B-01/);
  });

  it("clears stale local validation errors when switching to a saved zone", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    const zoneABtn = await waitForEditorReady();
    fireEvent.click(screen.getByRole("button", { name: "Lưu vùng" }));

    expect(screen.getByText(/Vui lòng nhập tên vùng\./)).toBeInTheDocument();
    expect(screen.getByText(/Đa giác cần tối thiểu 3 đỉnh\./)).toBeInTheDocument();

    fireEvent.click(zoneABtn);

    expect(
      screen.queryByText(/Vui lòng nhập tên vùng\./),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText(/Đa giác cần tối thiểu 3 đỉnh\./),
    ).not.toBeInTheDocument();
    expect((screen.getByLabelText("Tên vùng") as HTMLInputElement).value).toBe(
      "A-01",
    );
  });

  it("closes draft polygon when clicking vertex 1 with at least 3 vertices", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    await waitForEditorReady();

    const addVertexBtn = screen.getByRole("button", { name: "Thêm đỉnh" });
    fireEvent.click(addVertexBtn);
    fireEvent.click(addVertexBtn);
    fireEvent.click(addVertexBtn);

    expect(screen.queryByTestId("active-zone-polygon")).not.toBeInTheDocument();
    const closePolygonBtn = screen.getByRole("button", {
      name: "Đóng đa giác",
    });
    expect(closePolygonBtn).toBeEnabled();

    const firstVertexHandle = screen.getByTestId("draft-vertex-0");
    fireEvent.pointerDown(firstVertexHandle);

    expect(screen.getByTestId("active-zone-polygon")).toBeInTheDocument();
    expect(closePolygonBtn).toBeDisabled();
  });

  it("collapses coordinate precision table in details by default and auto-opens on polygon validation error", async () => {
    const { container } = render(<ZoneEditorPage onNavigate={vi.fn()} />);

    await waitForEditorReady();

    const details = container.querySelector("details.zone-form__details");
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute("open");

    const summary = screen.getByText("Tinh chỉnh tọa độ chính xác (bàn phím)");
    expect(summary).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Lưu vùng" }));

    const polygonError = await screen.findByText(/Đa giác cần tối thiểu 3 đỉnh\./);
    expect(polygonError).toBeInTheDocument();
    expect(details?.contains(polygonError)).toBe(false);
    expect(details).toHaveAttribute("open");
  });

  it("preselects camera specified via initialCameraId deep-link prop", async () => {
    render(<ZoneEditorPage initialCameraId="cam-2" onNavigate={vi.fn()} />);

    expect(await waitForEditorReady(/B-01/)).toBeInTheDocument();
    const cameraSelect = screen.getByLabelText(
      "Camera đang chọn",
    ) as HTMLSelectElement;
    expect(cameraSelect.value).toBe("cam-2");
  });

  it("renders r=12 vertex hit-target and supports keyboard arrow nudging", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    const zoneABtn = await waitForEditorReady();
    fireEvent.click(zoneABtn);

    const vertex0 = screen.getByTestId("draft-vertex-0");
    expect(vertex0).toHaveAttribute("r", "12");
    expect(vertex0).toHaveAttribute("role", "button");
    expect(vertex0).toHaveAttribute("tabindex", "0");

    fireEvent.focus(vertex0);
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(
      (screen.getByLabelText("Đỉnh 1 tọa độ x") as HTMLInputElement).value,
    ).toBe("0.105");

    fireEvent.keyDown(window, { key: "ArrowDown", shiftKey: true });
    expect(
      (screen.getByLabelText("Đỉnh 1 tọa độ y") as HTMLInputElement).value,
    ).toBe("0.22");
  });

  it("supports undo and redo via toolbar and keyboard shortcuts in both draw and edit modes", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    const zoneABtn = await waitForEditorReady();
    const undoBtn = screen.getByRole("button", { name: "Hoàn tác" });
    const redoBtn = screen.getByRole("button", { name: "Làm lại" });
    expect(undoBtn).toBeDisabled();
    expect(redoBtn).toBeDisabled();

    const addVertexBtn = screen.getByRole("button", { name: "Thêm đỉnh" });
    fireEvent.click(addVertexBtn);
    fireEvent.click(addVertexBtn);
    expect(undoBtn).toBeEnabled();
    expect(screen.getByTestId("draft-vertex-1")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "z", ctrlKey: true });
    expect(screen.queryByTestId("draft-vertex-1")).not.toBeInTheDocument();
    expect(redoBtn).toBeEnabled();

    fireEvent.keyDown(window, { key: "z", ctrlKey: true, shiftKey: true });
    expect(screen.getByTestId("draft-vertex-1")).toBeInTheDocument();

    fireEvent.click(undoBtn);
    expect(screen.queryByTestId("draft-vertex-1")).not.toBeInTheDocument();

    fireEvent.keyDown(window, { key: "y", ctrlKey: true });
    expect(screen.getByTestId("draft-vertex-1")).toBeInTheDocument();

    fireEvent.click(zoneABtn);
    const discardDialog = screen.getByRole("alertdialog");
    fireEvent.click(within(discardDialog).getByRole("button", { name: "Bỏ thay đổi" }));

    const x1Input = screen.getByLabelText("Đỉnh 1 tọa độ x") as HTMLInputElement;
    expect(x1Input.value).toBe("0.1");

    fireEvent.click(screen.getByRole("button", { name: "Dịch cả vùng sang phải" }));
    expect(x1Input.value).toBe("0.11");

    fireEvent.click(undoBtn);
    expect(x1Input.value).toBe("0.1");

    fireEvent.click(redoBtn);
    expect(x1Input.value).toBe("0.11");
  });

  it("resets draftClosed to false when undoing from 3 vertices down to 2 vertices in draw mode", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    await waitForEditorReady();

    const addVertexBtn = screen.getByRole("button", { name: "Thêm đỉnh" });
    fireEvent.click(addVertexBtn);
    fireEvent.click(addVertexBtn);
    fireEvent.click(addVertexBtn);

    const closePolygonBtn = screen.getByRole("button", {
      name: "Đóng đa giác",
    });
    expect(closePolygonBtn).toBeEnabled();
    fireEvent.click(closePolygonBtn);
    expect(screen.getByTestId("active-zone-polygon")).toBeInTheDocument();
    expect(closePolygonBtn).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Hoàn tác" }));

    await waitFor(() => {
      expect(screen.queryByTestId("active-zone-polygon")).not.toBeInTheDocument();
    });
    expect(screen.queryByTestId("draft-vertex-2")).not.toBeInTheDocument();
    expect(closePolygonBtn).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Làm lại" }));
    expect(screen.getByTestId("draft-vertex-2")).toBeInTheDocument();
    expect(closePolygonBtn).toBeEnabled();
    expect(screen.queryByTestId("active-zone-polygon")).not.toBeInTheDocument();
  });

  it("zooms directly via mouse wheel without Ctrl and anchors scroll to cursor position", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    await waitForEditorReady();
    const viewport = screen.getByTestId("zone-canvas-viewport");
    const frame = screen.getByTestId("zone-canvas-frame");

    const baseWidth = 800;
    const baseHeight = 450;
    Object.defineProperty(viewport, "clientWidth", {
      configurable: true,
      get: () => baseWidth,
    });
    Object.defineProperty(viewport, "clientHeight", {
      configurable: true,
      get: () => baseHeight,
    });
    Object.defineProperty(frame, "clientWidth", {
      configurable: true,
      get: () => {
        const pct = Number.parseFloat(frame.style.width || "100");
        return Math.round((pct / 100) * baseWidth);
      },
    });
    Object.defineProperty(frame, "clientHeight", {
      configurable: true,
      get: () => {
        const pct = Number.parseFloat(frame.style.width || "100");
        return Math.round((pct / 100) * baseHeight);
      },
    });
    vi.spyOn(viewport, "getBoundingClientRect").mockReturnValue({
      x: 100,
      y: 50,
      left: 100,
      top: 50,
      right: 900,
      bottom: 500,
      width: baseWidth,
      height: baseHeight,
      toJSON: () => ({}),
    });

    viewport.scrollLeft = 0;
    viewport.scrollTop = 0;

    // Cursor at offset (600, 90) inside viewport -> u = 0.75, v = 0.2
    fireEvent.wheel(viewport, {
      deltaY: -100,
      clientX: 700,
      clientY: 140,
      ctrlKey: false,
    });

    expect(screen.getByText("125%")).toBeInTheDocument();
    // New frame size: 1000 x 563 -> scrollLeft = 0.75*1000 - 600 = 150, scrollTop = 0.2*563 - 90 = 22.6
    expect(viewport.scrollLeft).toBeCloseTo(150, 0);
    expect(viewport.scrollTop).toBeCloseTo(22.6, 0);
  });

  it("anchors toolbar zoom button to viewport center when pointer is outside viewport", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    await waitForEditorReady();
    const viewport = screen.getByTestId("zone-canvas-viewport");
    const frame = screen.getByTestId("zone-canvas-frame");

    const baseWidth = 800;
    const baseHeight = 450;
    Object.defineProperty(viewport, "clientWidth", {
      configurable: true,
      get: () => baseWidth,
    });
    Object.defineProperty(viewport, "clientHeight", {
      configurable: true,
      get: () => baseHeight,
    });
    Object.defineProperty(frame, "clientWidth", {
      configurable: true,
      get: () => {
        const pct = Number.parseFloat(frame.style.width || "100");
        return Math.round((pct / 100) * baseWidth);
      },
    });
    Object.defineProperty(frame, "clientHeight", {
      configurable: true,
      get: () => {
        const pct = Number.parseFloat(frame.style.width || "100");
        return Math.round((pct / 100) * baseHeight);
      },
    });

    viewport.scrollLeft = 0;
    viewport.scrollTop = 0;

    // Ensure pointer is outside viewport
    fireEvent.pointerLeave(viewport);

    fireEvent.click(screen.getByRole("button", { name: "Phóng to ảnh" }));

    expect(screen.getByText("150%")).toBeInTheDocument();
    // Center anchor (400, 225): u=0.5, v=0.5; new frame 1200 x 675 -> scrollLeft = 200, scrollTop = 112.5
    expect(viewport.scrollLeft).toBeCloseTo(200, 0);
    expect(viewport.scrollTop).toBeCloseTo(112.5, 0);
  });

  it("shrinks polygon with 'Thu gọn viền (-6%)' and restores exact coordinates on undo", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    const zoneABtn = await waitForEditorReady();
    fireEvent.click(zoneABtn);

    const x1Input = screen.getByLabelText("Đỉnh 1 tọa độ x") as HTMLInputElement;
    const y1Input = screen.getByLabelText("Đỉnh 1 tọa độ y") as HTMLInputElement;
    const x2Input = screen.getByLabelText("Đỉnh 2 tọa độ x") as HTMLInputElement;
    expect(x1Input.value).toBe("0.1");
    expect(y1Input.value).toBe("0.2");
    expect(x2Input.value).toBe("0.3");

    const insetBtn = screen.getByRole("button", { name: "Thu gọn viền (-6%)" });
    expect(insetBtn).toBeEnabled();
    fireEvent.click(insetBtn);

    expect(x1Input.value).toBe("0.106");
    expect(y1Input.value).toBe("0.206");
    expect(x2Input.value).toBe("0.294");

    fireEvent.click(screen.getByRole("button", { name: "Hoàn tác" }));
    expect(x1Input.value).toBe("0.1");
    expect(y1Input.value).toBe("0.2");
    expect(x2Input.value).toBe("0.3");
  });

  it("shows non-blocking overlap warning against A-01 and clears it after shrinking gap", async () => {
    render(<ZoneEditorPage onNavigate={vi.fn()} />);

    const zoneABtn = await waitForEditorReady();
    fireEvent.click(zoneABtn);
    // Duplicate A-01 ([0.1,0.2]..[0.3,0.4]) -> shifted to [0.13,0.23]..[0.33,0.43] which overlaps A-01
    fireEvent.click(screen.getByRole("button", { name: "Nhân bản vùng" }));

    const warning = screen.getByRole("status");
    expect(warning).toHaveTextContent(
      /Đa giác đang chạm hoặc chồng lấn với ô đỗ:\s*A-01/,
    );
    // Non-blocking: Save button must stay enabled
    expect(screen.getByRole("button", { name: "Lưu vùng" })).toBeEnabled();

    // Move right so the duplicated slot touches A-01 along x = 0.3 ([0.3,0.2]..[0.5,0.4])
    fireEvent.change(screen.getByLabelText("Đỉnh 1 tọa độ x"), {
      target: { value: "0.3" },
    });
    fireEvent.change(screen.getByLabelText("Đỉnh 2 tọa độ x"), {
      target: { value: "0.5" },
    });
    fireEvent.change(screen.getByLabelText("Đỉnh 3 tọa độ x"), {
      target: { value: "0.5" },
    });
    fireEvent.change(screen.getByLabelText("Đỉnh 4 tọa độ x"), {
      target: { value: "0.3" },
    });
    expect(screen.getByRole("status")).toHaveTextContent(/A-01/);

    // Clicking "Thu gọn viền (-6%)" insets left edge from 0.3 -> 0.306, creating a clean gap
    fireEvent.click(screen.getByRole("button", { name: "Thu gọn viền (-6%)" }));
    expect(
      screen.queryByText(/Đa giác đang chạm hoặc chồng lấn với ô đỗ/),
    ).not.toBeInTheDocument();
  });
});
