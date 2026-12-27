import {
  spawn,
  spawnSync,
  type ChildProcessWithoutNullStreams,
} from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const REPO_ROOT = path.resolve(process.cwd(), "..", "..");
const DIST_INDEX = path.resolve(process.cwd(), "dist", "index.html");

const LAUNCH_TOKEN = "e2e-launch-token-smart-parking";
const SHUTDOWN_TOKEN = "e2e-shutdown-token-smart-parking";
const WORKER_TOKEN = "e2e-worker-token-smart-parking";

function resolvePythonBin(): string {
  const override = process.env.E2E_PYTHON?.trim();
  if (override) {
    return override;
  }
  const winVenv = path.join(REPO_ROOT, ".venv", "Scripts", "python.exe");
  if (existsSync(winVenv)) {
    return winVenv;
  }
  const posixVenv = path.join(REPO_ROOT, ".venv", "bin", "python");
  if (existsSync(posixVenv)) {
    return posixVenv;
  }
  return process.platform === "win32" ? "python" : "python3";
}

function getFreePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      if (!address || typeof address === "string") {
        server.close(() => reject(new Error("Could not allocate loopback port.")));
        return;
      }
      const { port } = address;
      server.close((err) => {
        if (err) {
          reject(err);
        } else {
          resolve(port);
        }
      });
    });
  });
}

function generateSampleJpeg(pythonBin: string): Buffer {
  const script = [
    "import base64, cv2, numpy as np",
    "img = np.full((360, 640, 3), (48, 56, 68), dtype=np.uint8)",
    "cv2.rectangle(img, (60, 60), (260, 220), (230, 230, 230), 2)",
    "cv2.rectangle(img, (340, 180), (580, 320), (0, 200, 240), 2)",
    "ok, buf = cv2.imencode('.jpg', img, [int(cv2.IMWRITE_JPEG_QUALITY), 80])",
    "assert ok",
    "print(base64.b64encode(buf.tobytes()).decode('ascii'))",
  ].join("; ");

  const res = spawnSync(pythonBin, ["-c", script], {
    cwd: REPO_ROOT,
    encoding: "utf-8",
  });
  if (res.status !== 0 || !res.stdout.trim()) {
    throw new Error(
      `Failed to generate sample JPEG via ${pythonBin}: ${res.stderr || res.stdout}`,
    );
  }
  return Buffer.from(res.stdout.trim(), "base64");
}

async function waitForBackendReady(
  baseUrl: string,
  timeoutMs = 15_000,
): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  let lastError = "backend not started";
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`${baseUrl}/api/health/ready`);
      if (res.ok) {
        return;
      }
      lastError = `HTTP ${res.status}`;
    } catch (err) {
      lastError = err instanceof Error ? err.message : String(err);
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Timed out waiting for ${baseUrl}/api/health/ready: ${lastError}`);
}

function utcNowIso(): string {
  return new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
}

async function assertNoSeriousA11yViolations(
  page: Page,
  contextLabel: string,
): Promise<void> {
  // Let short theme/hover CSS transitions settle so Axe measures steady-state contrast.
  await page.evaluate(async () => {
    const running = document.getAnimations();
    if (running.length > 0) {
      await Promise.all(running.map((anim) => anim.finished.catch(() => undefined)));
    }
  });
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  const severe = results.violations.filter(
    (v) => v.impact === "critical" || v.impact === "serious",
  );
  const summary = severe.map((v) => ({
    id: v.id,
    impact: v.impact,
    help: v.help,
    nodes: v.nodes.map((n) => ({
      target: n.target,
      failureSummary: n.failureSummary,
    })),
  }));
  expect(
    summary,
    `WCAG 2.2 AA critical/serious violations on ${contextLabel}`,
  ).toEqual([]);
}

test.describe("Full-Stack Real Backend + Built SPA E2E", () => {
  let tempDir: string;
  let sampleVideoPath: string;
  let sampleJpeg: Buffer;
  let baseUrl: string;
  let backendProc: ChildProcessWithoutNullStreams | null = null;
  let backendLogs = "";

  test.beforeAll(async () => {
    if (!existsSync(DIST_INDEX)) {
      throw new Error(
        `Missing built SPA at ${DIST_INDEX}. Run "npm run build" before "npm run test:e2e".`,
      );
    }

    const pythonBin = resolvePythonBin();
    sampleJpeg = generateSampleJpeg(pythonBin);

    tempDir = mkdtempSync(path.join(os.tmpdir(), "sp-e2e-"));
    sampleVideoPath = path.join(tempDir, "sample-lot.mp4");
    writeFileSync(sampleVideoPath, Buffer.from("synthetic-e2e-placeholder"));

    const port = await getFreePort();
    baseUrl = `http://127.0.0.1:${port}`;
    const dbPath = path.join(tempDir, "parking.db");

    backendProc = spawn(
      pythonBin,
      [
        "-m",
        "uvicorn",
        "apps.backend.main:create_app",
        "--factory",
        "--host",
        "127.0.0.1",
        "--port",
        String(port),
      ],
      {
        cwd: REPO_ROOT,
        env: {
          ...process.env,
          APP_HOST: "127.0.0.1",
          APP_PORT: String(port),
          APP_LAUNCH_TOKEN: LAUNCH_TOKEN,
          APP_SHUTDOWN_TOKEN: SHUTDOWN_TOKEN,
          APP_WORKER_TOKEN: WORKER_TOKEN,
          APP_DB_PATH: dbPath,
          APP_WORKER_SPAWN_ENABLED: "false",
        },
        stdio: "pipe",
      },
    );

    backendProc.stdout.on("data", (chunk: Buffer) => {
      backendLogs += chunk.toString("utf-8");
    });
    backendProc.stderr.on("data", (chunk: Buffer) => {
      backendLogs += chunk.toString("utf-8");
    });

    try {
      await waitForBackendReady(baseUrl);
    } catch (err) {
      throw new Error(
        `${err instanceof Error ? err.message : String(err)}\nBackend logs:\n${backendLogs}`,
      );
    }
  });

  test.afterAll(async () => {
    if (backendProc && backendProc.exitCode === null) {
      try {
        await fetch(`${baseUrl}/__internal/shutdown`, {
          method: "POST",
          headers: { "X-Shutdown-Token": SHUTDOWN_TOKEN },
        });
      } catch {
        // Fallback to terminate below if soft shutdown failed.
      }
      await new Promise<void>((resolve) => {
        const timer = setTimeout(() => {
          backendProc?.kill("SIGTERM");
          resolve();
        }, 4000);
        backendProc?.once("exit", () => {
          clearTimeout(timer);
          resolve();
        });
      });
    }
    if (tempDir) {
      rmSync(tempDir, { recursive: true, force: true });
    }
  });

  test("executes real launch cookie, 4 screens, SSE/MJPEG, Radix Tabs/Dialog, and zero CSP/console errors", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    const consoleErrors: string[] = [];

    page.on("pageerror", (error) => {
      pageErrors.push(error.message);
    });
    page.on("console", (msg) => {
      if (msg.type() === "error") {
        const text = msg.text();
        const url = msg.location().url;
        // Ignore the two deliberate network errors exercised by this test:
        // (1) initial 503 snapshot before first frame upload, (2) aborted MJPEG stream for retry test.
        if (text.includes("503") && url.includes("/snapshot")) {
          return;
        }
        if (text.includes("ERR_FAILED") && url.includes("/stream")) {
          return;
        }
        consoleErrors.push(`${text} (${url})`);
      }
    });

    // 1) Launch via Desktop Shell Seam one-time token -> HttpOnly SameSite=Strict cookie -> "/"
    await page.goto(`${baseUrl}/__launch?t=${encodeURIComponent(LAUNCH_TOKEN)}`);
    await expect(page).toHaveURL(`${baseUrl}/`);
    await expect(
      page.getByRole("heading", { name: "Giám sát trực tiếp" }),
    ).toBeVisible();
    await expect(
      page.getByText("Chưa có camera nào được cấu hình"),
    ).toBeVisible();

    // WCAG 2.2 AA scan: Live Monitor (Light Mode)
    await assertNoSeriousA11yViolations(page, "Live Monitor (light)");

    // Verify Dark Mode & Sidebar collapse work on real browser
    await page.getByRole("button", { name: /Chuyển sang chế độ tối/ }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await assertNoSeriousA11yViolations(page, "Live Monitor (dark)");
    await page.getByRole("button", { name: "Thu gọn thanh điều hướng" }).click();
    await expect(page.locator(".app-shell")).toHaveClass(/app-shell--collapsed/);
    await page.getByRole("button", { name: "Mở rộng thanh điều hướng" }).click();
    await expect(page.locator(".app-shell")).not.toHaveClass(
      /app-shell--collapsed/,
    );

    // 2) System Health -> create camera, verify Radix Tabs preserve dirty settings, save settings
    await page.getByRole("link", { name: "Camera & Hệ thống" }).click();
    await expect(page).toHaveURL(`${baseUrl}/health`);
    await assertNoSeriousA11yViolations(page, "System Health (dark)");
    await page.getByRole("button", { name: /Chuyển sang chế độ sáng/ }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    await assertNoSeriousA11yViolations(page, "System Health (light)");

    await page.getByRole("button", { name: "Thêm camera", exact: true }).click();
    await page.getByLabel("Tên camera").fill("Cổng A — E2E");
    await page.getByLabel("Loại nguồn").selectOption("VIDEO_FILE");
    await page
      .getByLabel("Đường dẫn camera (RTSP) hoặc tệp video")
      .fill(sampleVideoPath);
    await page.getByRole("button", { name: "Tạo camera" }).click();
    await expect(page.getByText('Đã thêm camera "Cổng A — E2E".')).toBeVisible();

    // Test Radix Tabs dirty preservation + worker_max_fps preset & WCAG scan
    await page.getByRole("tab", { name: /Cấu hình hệ thống/ }).click();
    const ttlInput = page.getByLabel(/Thời gian lưu ảnh bằng chứng/);
    await ttlInput.fill("21");
    await page.getByRole("button", { name: "Mượt (2.5)" }).click();
    const fpsInput = page.getByLabel(
      "Giới hạn tốc độ xử lý mỗi camera (khung/giây)",
    );
    await expect(fpsInput).toHaveValue("2.5");
    await assertNoSeriousA11yViolations(page, "System Health Settings (light)");
    await page.getByRole("tab", { name: /Nhật ký sự kiện/ }).click();
    await page.getByRole("tab", { name: /Cấu hình hệ thống/ }).click();
    await expect(ttlInput).toHaveValue("21");
    await expect(fpsInput).toHaveValue("2.5");
    await page.getByRole("button", { name: "Lưu cấu hình" }).click();
    await expect(page.getByText(/Đã lưu cấu hình thành công/)).toBeVisible();

    // Deep-link from camera table row -> /zones?camera=<id>
    await page.getByRole("tab", { name: /Tổng quan & Camera/ }).click();
    const camRow = page.locator("tbody tr", { hasText: "Cổng A — E2E" });
    await camRow.getByRole("button", { name: "Thiết kế vùng" }).click();
    await expect(page).toHaveURL(/\/zones\?camera=/);

    const cameraId = new URL(page.url()).searchParams.get("camera");
    expect(cameraId).toBeTruthy();

    // 3) Upload real JPEG frame + ONLINE event via real worker bridge endpoints
    const frameRes = await fetch(
      `${baseUrl}/__internal/worker/cameras/${encodeURIComponent(cameraId!)}/frame`,
      {
        method: "PUT",
        headers: {
          "Content-Type": "image/jpeg",
          "X-Worker-Token": WORKER_TOKEN,
        },
        body: new Uint8Array(sampleJpeg),
      },
    );
    expect(frameRes.status).toBe(204);

    const now1 = utcNowIso();
    const onlineBatchRes = await fetch(`${baseUrl}/__internal/worker/events`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Worker-Token": WORKER_TOKEN,
      },
      body: JSON.stringify({
        schema_version: 1,
        message_type: "WORKER_EVENT_BATCH_REQUEST",
        batch_id: "batch-e2e-1",
        worker_id: "worker-e2e",
        camera_id: cameraId,
        sequence_no: 1,
        sent_at: now1,
        metrics: {
          fps: 4.5,
          inference_ms: 42.0,
          provider: "CPU",
          worker_rss_mb: 120.5,
          last_frame_at: now1,
        },
        events: [
          {
            event_id: "evt-e2e-online",
            event_type: "CONNECTIVITY_CHANGE",
            occurred_at: now1,
            previous_connectivity: "OFFLINE",
            new_connectivity: "ONLINE",
            message: "Camera online for E2E",
          },
        ],
      }),
    });
    expect(onlineBatchRes.status).toBe(200);

    // Reload snapshot in Zone Editor and draw PARKING_SLOT A-01 + NO_PARKING NP-01
    await page.getByRole("button", { name: "Tải lại ảnh" }).click();
    const snapshotImg = page.getByAltText("Ảnh tham chiếu camera để thiết kế vùng");
    await expect(snapshotImg).toBeVisible();
    await expect
      .poll(() =>
        snapshotImg.evaluate((el) => (el as HTMLImageElement).naturalWidth),
      )
      .toBe(640);

    const svg = page.locator("svg.media-frame__overlay");
    const box = await svg.boundingBox();
    expect(box).not.toBeNull();
    const clickNorm = async (nx: number, ny: number): Promise<void> => {
      await page.mouse.click(box!.x + box!.width * nx, box!.y + box!.height * ny);
    };

    // Draw A-01, close by clicking vertex #1, and exercise "Thu gọn viền (-6%)"
    await clickNorm(0.12, 0.2);
    await clickNorm(0.38, 0.2);
    await clickNorm(0.38, 0.55);
    await clickNorm(0.12, 0.55);
    await page.getByTestId("draft-vertex-0").click();
    await page.getByRole("button", { name: "Thu gọn viền (-6%)" }).click();
    await page.getByLabel("Tên vùng").fill("A-01");
    await assertNoSeriousA11yViolations(page, "Zone Editor (light)");
    await page.getByRole("button", { name: "Lưu vùng" }).click();
    await expect(page.getByText('Đã tạo vùng "A-01".')).toBeVisible();

    // Draw NP-01 (NO_PARKING)
    await clickNorm(0.55, 0.52);
    await clickNorm(0.88, 0.52);
    await clickNorm(0.88, 0.86);
    await clickNorm(0.55, 0.86);
    await page.getByRole("button", { name: "Khép kín vùng" }).click();
    await page.getByLabel("Tên vùng").fill("NP-01");
    await page.getByLabel("Loại vùng").selectOption("NO_PARKING");
    await page.getByLabel("Thời gian đỗ tối đa (giây)").fill("15");
    await page.getByRole("button", { name: "Lưu vùng" }).click();
    await expect(page.getByText('Đã tạo vùng "NP-01".')).toBeVisible();

    // Read created zone IDs via internal worker config endpoint
    const configRes = await fetch(`${baseUrl}/__internal/worker/config`, {
      headers: { "X-Worker-Token": WORKER_TOKEN },
    });
    expect(configRes.status).toBe(200);
    const workerConfig = (await configRes.json()) as {
      settings: { worker_max_fps: number | null };
      cameras: Array<{
        camera_id: string;
        zones: Array<{ zone_id: string; label: string }>;
      }>;
    };
    expect(workerConfig.settings.worker_max_fps).toBe(2.5);
    const camCfg = workerConfig.cameras.find((c) => c.camera_id === cameraId);
    const slotZoneId = camCfg?.zones.find((z) => z.label === "A-01")?.zone_id;
    const noParkingZoneId = camCfg?.zones.find((z) => z.label === "NP-01")?.zone_id;
    expect(slotZoneId).toBeTruthy();
    expect(noParkingZoneId).toBeTruthy();

    // 4) Live Monitor -> verify real MJPEG + real SSE updates + real mouse click on MJPEG retry button
    await page.getByRole("link", { name: "Giám sát trực tiếp" }).click();
    await expect(page).toHaveURL(`${baseUrl}/`);
    await expect(page.getByTestId("kpi-total")).toContainText("1");

    const liveImg = page.getByAltText("Luồng camera trực tiếp Cổng A — E2E");
    await expect(liveImg).toBeVisible();
    // Push a second live frame so Chromium's multipart/x-mixed-replace parser flushes the first boundary.
    const pushFrame = async (): Promise<void> => {
      const res = await fetch(
        `${baseUrl}/__internal/worker/cameras/${encodeURIComponent(cameraId!)}/frame`,
        {
          method: "PUT",
          headers: {
            "Content-Type": "image/jpeg",
            "X-Worker-Token": WORKER_TOKEN,
          },
          body: new Uint8Array(sampleJpeg),
        },
      );
      expect(res.status).toBe(204);
    };
    await pushFrame();
    await expect
      .poll(async () => {
        await pushFrame();
        return liveImg.evaluate((el) => (el as HTMLImageElement).naturalWidth);
      })
      .toBe(640);

    // Push real worker events (slot EMPTY + violation OPEN with anonymized JPEG) and verify live SSE push
    const now2 = utcNowIso();
    const eventBatchRes = await fetch(`${baseUrl}/__internal/worker/events`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Worker-Token": WORKER_TOKEN,
      },
      body: JSON.stringify({
        schema_version: 1,
        message_type: "WORKER_EVENT_BATCH_REQUEST",
        batch_id: "batch-e2e-2",
        worker_id: "worker-e2e",
        camera_id: cameraId,
        sequence_no: 2,
        sent_at: now2,
        metrics: {
          fps: 4.8,
          inference_ms: 40.0,
          provider: "CPU",
          worker_rss_mb: 122.0,
          last_frame_at: now2,
        },
        events: [
          {
            event_id: "evt-e2e-slot",
            event_type: "SLOT_STATES_SYNC",
            occurred_at: now2,
            slots: [
              {
                zone_id: slotZoneId,
                status: "EMPTY",
                confidence: 0.96,
                updated_at: now2,
              },
            ],
          },
          {
            event_id: "evt-e2e-vio",
            event_type: "VIOLATION_OPENED",
            occurred_at: now2,
            violation_id: "vio-e2e-1",
            zone_id: noParkingZoneId,
            started_at: now2,
            detected_at: now2,
            duration_sec: 16,
            snapshot: {
              snapshot_id: "snap-e2e-1",
              captured_at: now2,
              anonymized: true,
              mime_type: "image/jpeg",
              image_base64: sampleJpeg.toString("base64"),
            },
          },
        ],
      }),
    });
    expect(eventBatchRes.status).toBe(200);

    await expect(page.getByTestId("kpi-empty")).toContainText("1");
    await expect(page.getByTestId("open-violation-vio-e2e-1")).toBeVisible();

    // Verify real browser hit-testing on MJPEG error retry button (PolygonOverlay must NOT block clicks)
    let interceptedOnce = false;
    await page.route("**/api/v1/cameras/*/stream*", async (route) => {
      if (!interceptedOnce) {
        interceptedOnce = true;
        await route.abort("failed");
        return;
      }
      await route.continue();
    });
    await page.getByRole("button", { name: "Tạm dừng luồng" }).click();
    await page.getByRole("button", { name: "Tiếp tục luồng" }).click();

    const retryStreamBtn = page.getByRole("button", { name: "Thử kết nối lại" });
    await expect(retryStreamBtn).toBeVisible();
    await retryStreamBtn.click();
    await expect(retryStreamBtn).toBeHidden();
    await page.unroute("**/api/v1/cameras/*/stream*");

    // 5) Violations -> Radix Dialog + real anonymized evidence blob + OPEN -> ACKNOWLEDGED -> RESOLVED
    await page.getByRole("link", { name: "Vi phạm đỗ sai" }).click();
    await expect(page).toHaveURL(`${baseUrl}/violations`);

    const vioRow = page.locator("tbody tr", { hasText: "NP-01" });
    await expect(vioRow).toBeVisible();
    await assertNoSeriousA11yViolations(page, "Violations (light)");
    await vioRow.getByRole("button", { name: "Xem chi tiết" }).click();

    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    const evidenceImg = dialog.getByAltText(/Ảnh bằng chứng vi phạm/);
    await expect(evidenceImg).toBeVisible();
    await expect
      .poll(() =>
        evidenceImg.evaluate((el) => (el as HTMLImageElement).naturalWidth),
      )
      .toBe(640);

    // Open evidence Lightbox and confirm Escape closes ONLY the Lightbox while parent modal remains open
    await dialog.getByRole("button", { name: "Phóng to ảnh", exact: true }).click();
    const lightbox = page.getByTestId("evidence-lightbox");
    await expect(lightbox).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(lightbox).toBeHidden();
    await expect(dialog).toBeVisible();

    await dialog.getByRole("button", { name: "Xác nhận đã thấy" }).click();
    await expect(dialog.getByText("Đã xác nhận")).toBeVisible();
    await dialog.getByRole("button", { name: "Đánh dấu đã xử lý" }).click();
    const confirmResolve = page.getByRole("alertdialog");
    await expect(confirmResolve).toBeVisible();
    await expect(
      confirmResolve.getByText(/Xe vẫn đang hiện diện trong vùng cấm/),
    ).toBeVisible();
    await confirmResolve
      .getByRole("button", { name: "Đánh dấu đã xử lý" })
      .click();
    await expect(dialog.getByText("Vi phạm đã được đóng.")).toBeVisible();
    await dialog.getByRole("button", { name: "Đóng cửa sổ" }).click();
    await expect(dialog).toBeHidden();

    // Assert 0 uncaught runtime / CSP / console errors across the entire flow
    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });
});
