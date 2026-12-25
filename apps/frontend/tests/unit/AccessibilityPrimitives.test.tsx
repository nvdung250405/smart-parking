import { useState } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../../src/App";
import type {
  CameraListResponse,
  CameraStatusLogListResponse,
  LotOccupancySummary,
  LotSlotsResponse,
  SystemHealthResponse,
  SystemSettingsResponse,
  ViolationListResponse,
  ZoneListResponse,
} from "../../src/api/types";
import { AppShell } from "../../src/components/AppShell";
import { ConfirmDialog } from "../../src/components/ConfirmDialog";
import { ErrorBoundary } from "../../src/components/ErrorBoundary";

class FakeEventSource {
  public readonly url: string;
  public readonly withCredentials: boolean;

  constructor(url: string | URL, init?: EventSourceInit) {
    this.url = String(url);
    this.withCredentials = init?.withCredentials ?? false;
  }

  public addEventListener(): void {}

  public removeEventListener(): void {}

  public close(): void {}
}

const EMPTY_CAMERAS: CameraListResponse = { items: [] };

const EMPTY_SUMMARY: LotOccupancySummary = {
  lot_id: "default-lot",
  lot_name: "Bãi xe trung tâm",
  active_cameras: 0,
  online_cameras: 0,
  total_slots: 0,
  empty_slots: 0,
  occupied_slots: 0,
  unknown_slots: 0,
  updated_at: null,
  cameras: [],
};

const EMPTY_SLOTS: LotSlotsResponse = {
  lot_id: "default-lot",
  updated_at: null,
  items: [],
};

const EMPTY_ZONES: ZoneListResponse = { items: [] };

const EMPTY_VIOLATIONS: ViolationListResponse = {
  items: [],
  pagination: {
    limit: 50,
    next_cursor: null,
    has_more: false,
  },
};

const SAMPLE_HEALTH: SystemHealthResponse = {
  worker_status: "NO_CAMERAS",
  worker_pid: 1234,
  worker_rss_mb: 128,
  execution_provider: "CPU",
  snapshot_storage_used_mb: 0,
  snapshot_quota_mb: 1024,
  config_version: 1,
  server_time: "2026-12-25T09:00:00Z",
  cameras: [],
};

const SAMPLE_SETTINGS: SystemSettingsResponse = {
  ttl_days: 7,
  debounce_occupied_sec: 3,
  debounce_empty_sec: 3,
  grace_period_sec: 5,
  default_violation_threshold_sec: 15,
  camera_offline_timeout_sec: 10,
  bottom_band_ratio: 0.25,
  snapshot_quota_mb: 1024,
  config_version: 1,
  lan_readonly_enabled: false,
  updated_at: "2026-12-25T09:00:00Z",
};

const EMPTY_LOGS: CameraStatusLogListResponse = {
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

function ConfirmDialogHarness({
  onCancelSpy,
}: {
  onCancelSpy?: (() => void) | undefined;
}) {
  const [open, setOpen] = useState(false);

  return (
    <div>
      <button type="button" onClick={() => setOpen(true)}>
        Mở hộp thoại xác nhận
      </button>
      <ConfirmDialog
        open={open}
        title="Xác nhận xóa vùng"
        message="Bạn có chắc chắn muốn xóa vùng này không?"
        confirmLabel="Xóa vùng"
        onConfirm={() => setOpen(false)}
        onCancel={() => {
          onCancelSpy?.();
          setOpen(false);
        }}
      />
    </div>
  );
}

describe("ConfirmDialog focus trap", () => {
  it("moves focus into dialog, wraps Tab and Shift+Tab inside dialog, and restores focus on close", async () => {
    const user = userEvent.setup();
    render(<ConfirmDialogHarness />);

    const triggerButton = screen.getByRole("button", {
      name: "Mở hộp thoại xác nhận",
    });
    await user.click(triggerButton);

    const cancelButton = screen.getByRole("button", { name: "Hủy" });
    const confirmButton = screen.getByRole("button", { name: "Xóa vùng" });

    expect(cancelButton).toHaveFocus();

    await user.tab();
    expect(confirmButton).toHaveFocus();

    await user.tab();
    expect(cancelButton).toHaveFocus();

    await user.tab({ shift: true });
    expect(confirmButton).toHaveFocus();

    await user.tab({ shift: true });
    expect(cancelButton).toHaveFocus();

    await user.click(cancelButton);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(triggerButton).toHaveFocus();
  });

  it("closes on Escape exactly once and restores focus to trigger button", async () => {
    const user = userEvent.setup();
    const onCancelSpy = vi.fn();
    render(<ConfirmDialogHarness onCancelSpy={onCancelSpy} />);

    const triggerButton = screen.getByRole("button", {
      name: "Mở hộp thoại xác nhận",
    });
    await user.click(triggerButton);

    expect(screen.getByRole("alertdialog")).toBeInTheDocument();

    await user.keyboard("{Escape}");

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(onCancelSpy).toHaveBeenCalledTimes(1);
    expect(triggerButton).toHaveFocus();
  });
});

describe("AppShell skip link, theme, and sidebar collapse", () => {
  beforeEach(() => {
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  afterEach(() => {
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it("renders skip link targeting #main-content before sidebar and main landmark", () => {
    const { container } = render(
      <AppShell currentRoute="/" onNavigate={vi.fn()}>
        <p>Nội dung thử nghiệm</p>
      </AppShell>,
    );

    const skipLink = screen.getByRole("link", {
      name: "Bỏ qua tới nội dung chính",
    });
    expect(skipLink).toHaveAttribute("href", "#main-content");
    expect(skipLink).toHaveClass("skip-link");

    const shell = container.querySelector(".app-shell");
    expect(shell?.firstElementChild).toBe(skipLink);

    const main = screen.getByRole("main");
    expect(main).toHaveAttribute("id", "main-content");
    expect(main).toHaveAttribute("tabindex", "-1");
  });

  it("toggles dark mode and collapsible sidebar with localStorage persistence", async () => {
    const user = userEvent.setup();
    const { container } = render(
      <AppShell currentRoute="/" onNavigate={vi.fn()}>
        <p>Nội dung thử nghiệm</p>
      </AppShell>,
    );

    expect(document.documentElement.dataset.theme).toBe("light");

    const themeBtn = screen.getByRole("button", {
      name: "Chuyển sang chế độ tối",
    });
    expect(themeBtn).toHaveAttribute("aria-pressed", "false");
    await user.click(themeBtn);

    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(window.localStorage.getItem("smart-parking-theme")).toBe("dark");
    expect(
      screen.getByRole("button", { name: "Chuyển sang chế độ sáng" }),
    ).toHaveAttribute("aria-pressed", "true");

    const collapseBtn = screen.getByRole("button", {
      name: "Thu gọn thanh điều hướng",
    });
    expect(collapseBtn).toHaveAttribute("aria-expanded", "true");
    expect(within(collapseBtn).getByText("Thu gọn")).toBeInTheDocument();
    await user.click(collapseBtn);

    expect(container.querySelector(".app-shell--collapsed")).not.toBeNull();
    expect(
      window.localStorage.getItem("smart-parking-sidebar-collapsed"),
    ).toBe("true");
    const expandBtn = screen.getByRole("button", {
      name: "Mở rộng thanh điều hướng",
    });
    expect(expandBtn).toHaveAttribute("aria-expanded", "false");
    expect(within(expandBtn).getByText("Mở rộng")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Thiết kế vùng" }),
    ).toBeInTheDocument();
  });
});

describe("App document title", () => {
  const originalEventSource = globalThis.EventSource;
  const originalTitle = document.title;

  beforeEach(() => {
    window.history.pushState(null, "", "/");
    globalThis.EventSource = FakeEventSource as unknown as typeof EventSource;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/summary")) {
          return Promise.resolve(makeJsonResponse(EMPTY_SUMMARY));
        }
        if (url.includes("/slots")) {
          return Promise.resolve(makeJsonResponse(EMPTY_SLOTS));
        }
        if (url.includes("/zones")) {
          return Promise.resolve(makeJsonResponse(EMPTY_ZONES));
        }
        if (url.includes("/violations")) {
          return Promise.resolve(makeJsonResponse(EMPTY_VIOLATIONS));
        }
        if (url.includes("/system/health")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_HEALTH));
        }
        if (url.includes("/system/settings")) {
          return Promise.resolve(makeJsonResponse(SAMPLE_SETTINGS));
        }
        if (url.includes("/system/logs")) {
          return Promise.resolve(makeJsonResponse(EMPTY_LOGS));
        }
        if (url.includes("/cameras")) {
          return Promise.resolve(makeJsonResponse(EMPTY_CAMERAS));
        }
        return Promise.resolve(new Response("Not Found", { status: 404 }));
      }),
    );
  });

  afterEach(() => {
    document.title = originalTitle;
    window.history.pushState(null, "", "/");
    globalThis.EventSource = originalEventSource;
    vi.unstubAllGlobals();
  });

  it("updates document.title across all four routes", async () => {
    const user = userEvent.setup();
    render(<App />);

    await waitFor(() => {
      expect(document.title).toBe("Giám sát trực tiếp — Smart Parking");
    });

    await user.click(screen.getByRole("link", { name: "Thiết kế vùng" }));
    await waitFor(() => {
      expect(document.title).toBe("Thiết kế vùng — Smart Parking");
    });
    expect(
      await screen.findByRole("heading", { name: "Thiết kế vùng" }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: "Vi phạm đỗ sai" }));
    await waitFor(() => {
      expect(document.title).toBe("Vi phạm đỗ sai — Smart Parking");
    });
    expect(
      await screen.findByRole("heading", { name: "Vi phạm đỗ sai" }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: "Camera & Hệ thống" }));
    await waitFor(() => {
      expect(document.title).toBe("Camera & Hệ thống — Smart Parking");
    });
    expect(
      await screen.findByRole("heading", { name: "Camera & Hệ thống" }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: "Giám sát trực tiếp" }));
    await waitFor(() => {
      expect(document.title).toBe("Giám sát trực tiếp — Smart Parking");
    });
  });

  it("guards route navigation with ConfirmDialog when settings form has unsaved edits", async () => {
    const user = userEvent.setup();
    render(<App />);

    await user.click(screen.getByRole("link", { name: "Camera & Hệ thống" }));
    await user.click(
      await screen.findByRole("tab", { name: /Cấu hình hệ thống/ }),
    );
    const ttlInput = await screen.findByLabelText(/Thời gian lưu ảnh bằng chứng/);
    await user.clear(ttlInput);
    await user.type(ttlInput, "14");

    await user.click(screen.getByRole("link", { name: "Giám sát trực tiếp" }));
    const dialog = screen.getByRole("alertdialog");
    expect(
      within(dialog).getByText("Rời khỏi trang hiện tại?"),
    ).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Ở lại" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(document.title).toBe("Camera & Hệ thống — Smart Parking");

    await user.click(screen.getByRole("link", { name: "Giám sát trực tiếp" }));
    const confirmDialog = screen.getByRole("alertdialog");
    await user.click(
      within(confirmDialog).getByRole("button", { name: "Rời trang" }),
    );
    await waitFor(() => {
      expect(document.title).toBe("Giám sát trực tiếp — Smart Parking");
    });
  });

  it("guards browser popstate navigation with ConfirmDialog when form has unsaved edits", async () => {
    const user = userEvent.setup();
    render(<App />);

    await user.click(screen.getByRole("link", { name: "Camera & Hệ thống" }));
    await user.click(
      await screen.findByRole("tab", { name: /Cấu hình hệ thống/ }),
    );
    const ttlInput = await screen.findByLabelText(/Thời gian lưu ảnh bằng chứng/);
    await user.clear(ttlInput);
    await user.type(ttlInput, "18");

    window.history.replaceState(null, "", "/");
    fireEvent(window, new PopStateEvent("popstate"));

    const dialog = await screen.findByRole("alertdialog");
    expect(
      within(dialog).getByText("Rời khỏi trang hiện tại?"),
    ).toBeInTheDocument();
    expect(window.location.pathname).toBe("/health");

    await user.click(within(dialog).getByRole("button", { name: "Ở lại" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(window.location.pathname).toBe("/health");
    expect((ttlInput as HTMLInputElement).value).toBe("18");

    window.history.replaceState(null, "", "/");
    fireEvent(window, new PopStateEvent("popstate"));

    const dialog2 = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog2).getByRole("button", { name: "Rời trang" }),
    );
    await waitFor(() => {
      expect(document.title).toBe("Giám sát trực tiếp — Smart Parking");
      expect(window.location.pathname).toBe("/");
    });
  });

  it("deep-links to /zones?camera=cam-2 and preserves query string on popstate dirty guard", async () => {
    const user = userEvent.setup();
    const originalCreateObjectURL = URL.createObjectURL;
    const originalRevokeObjectURL = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:mock-deeplink");
    URL.revokeObjectURL = vi.fn();

    const twoCameras: CameraListResponse = {
      items: [
        {
          camera_id: "cam-1",
          lot_id: "default-lot",
          name: "Camera 1",
          source_type: "RTSP",
          source_uri_masked: "rtsp://***@10.0.0.1/s",
          loop_enabled: false,
          enabled: true,
          connectivity: "ONLINE",
          last_frame_at: "2026-12-25T09:00:00Z",
          last_heartbeat_at: "2026-12-25T09:00:00Z",
          last_error_message: null,
          created_at: "2026-12-25T08:00:00Z",
          updated_at: "2026-12-25T09:00:00Z",
        },
        {
          camera_id: "cam-2",
          lot_id: "default-lot",
          name: "Camera 2",
          source_type: "RTSP",
          source_uri_masked: "rtsp://***@10.0.0.2/s",
          loop_enabled: false,
          enabled: true,
          connectivity: "ONLINE",
          last_frame_at: "2026-12-25T09:00:00Z",
          last_heartbeat_at: "2026-12-25T09:00:00Z",
          last_error_message: null,
          created_at: "2026-12-25T08:00:00Z",
          updated_at: "2026-12-25T09:00:00Z",
        },
      ],
    };

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/snapshot")) {
          return Promise.resolve(
            new Response(new Blob(["jpg"], { type: "image/jpeg" }), {
              status: 200,
              headers: { "Content-Type": "image/jpeg" },
            }),
          );
        }
        if (url.includes("/summary")) {
          return Promise.resolve(makeJsonResponse(EMPTY_SUMMARY));
        }
        if (url.includes("/slots")) {
          return Promise.resolve(makeJsonResponse(EMPTY_SLOTS));
        }
        if (url.includes("/zones")) {
          return Promise.resolve(makeJsonResponse(EMPTY_ZONES));
        }
        if (url.includes("/violations")) {
          return Promise.resolve(makeJsonResponse(EMPTY_VIOLATIONS));
        }
        if (url.includes("/cameras")) {
          return Promise.resolve(makeJsonResponse(twoCameras));
        }
        return Promise.resolve(new Response("Not Found", { status: 404 }));
      }),
    );

    try {
      render(<App />);

      const cam2Card = await screen.findByTestId("camera-card-cam-2");
      await user.click(
        within(cam2Card).getByRole("button", { name: "Thiết kế vùng" }),
      );

      await waitFor(() => {
        expect(window.location.pathname).toBe("/zones");
        expect(window.location.search).toBe("?camera=cam-2");
      });

      const cameraSelect = (await screen.findByLabelText(
        "Camera đang chọn",
      )) as HTMLSelectElement;
      await waitFor(() => {
        expect(cameraSelect.value).toBe("cam-2");
      });

      await user.selectOptions(cameraSelect, "cam-1");
      await waitFor(() => {
        expect(`${window.location.pathname}${window.location.search}`).toBe(
          "/zones?camera=cam-1",
        );
      });

      const labelInput = screen.getByLabelText("Tên vùng");
      await user.type(labelInput, "Draft-Cam1");

      window.history.replaceState(null, "", "/");
      fireEvent(window, new PopStateEvent("popstate"));

      const dialog = await screen.findByRole("alertdialog");
      expect(
        within(dialog).getByText("Rời khỏi trang hiện tại?"),
      ).toBeInTheDocument();
      expect(`${window.location.pathname}${window.location.search}`).toBe(
        "/zones?camera=cam-1",
      );

      await user.click(within(dialog).getByRole("button", { name: "Ở lại" }));
      expect(`${window.location.pathname}${window.location.search}`).toBe(
        "/zones?camera=cam-1",
      );

      window.history.replaceState(null, "", "/");
      fireEvent(window, new PopStateEvent("popstate"));
      const dialog2 = await screen.findByRole("alertdialog");
      await user.click(
        within(dialog2).getByRole("button", { name: "Rời trang" }),
      );

      await waitFor(() => {
        expect(window.location.pathname).toBe("/");
        expect(window.location.search).toBe("");
      });
    } finally {
      URL.createObjectURL = originalCreateObjectURL;
      URL.revokeObjectURL = originalRevokeObjectURL;
    }
  });
});

describe("ErrorBoundary", () => {
  it("catches render errors and recovers on retry", async () => {
    const user = userEvent.setup();
    const consoleErrorSpy = vi
      .spyOn(console, "error")
      .mockImplementation(() => {});
    let shouldThrow = true;

    function FlakyChild() {
      if (shouldThrow) {
        throw new Error("Boom render error");
      }
      return <p>Khôi phục thành công</p>;
    }

    try {
      render(
        <ErrorBoundary resetKey="k1">
          <FlakyChild />
        </ErrorBoundary>,
      );

      expect(screen.getByText("Đã xảy ra lỗi hiển thị")).toBeInTheDocument();
      expect(screen.getByText("Boom render error")).toBeInTheDocument();

      shouldThrow = false;
      await user.click(screen.getByRole("button", { name: "Thử tải lại" }));

      expect(screen.getByText("Khôi phục thành công")).toBeInTheDocument();
    } finally {
      consoleErrorSpy.mockRestore();
    }
  });
});
