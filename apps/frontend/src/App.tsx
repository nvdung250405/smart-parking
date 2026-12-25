import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  AppShell,
  type AppNavigateTarget,
  type AppRoute,
} from "./components/AppShell";
import { ConfirmDialog } from "./components/ConfirmDialog";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { StatePanel } from "./components/StatePanel";
import { LiveMonitorPage } from "./features/live-monitor/LiveMonitorPage";

const ZoneEditorPage = lazy(() =>
  import("./features/zone-editor/ZoneEditorPage").then((m) => ({
    default: m.ZoneEditorPage,
  })),
);
const ViolationsPage = lazy(() =>
  import("./features/violations/ViolationsPage").then((m) => ({
    default: m.ViolationsPage,
  })),
);
const SystemHealthPage = lazy(() =>
  import("./features/system-health/SystemHealthPage").then((m) => ({
    default: m.SystemHealthPage,
  })),
);

interface AppLocation {
  route: AppRoute;
  search: string;
}

const ROUTE_TITLES: Record<AppRoute, string> = {
  "/": "Giám sát trực tiếp — Smart Parking",
  "/zones": "Thiết kế vùng — Smart Parking",
  "/violations": "Vi phạm đỗ sai — Smart Parking",
  "/health": "Camera & Hệ thống — Smart Parking",
};

function normalizeRoute(pathname: string): AppRoute {
  switch (pathname) {
    case "/zones":
      return "/zones";
    case "/violations":
      return "/violations";
    case "/health":
      return "/health";
    default:
      return "/";
  }
}

function parseLocation(pathname: string, search: string): AppLocation {
  return {
    route: normalizeRoute(pathname),
    search: search.startsWith("?") ? search : search ? `?${search}` : "",
  };
}

function parseNavigateTarget(target: AppNavigateTarget): AppLocation {
  const queryIndex = target.indexOf("?");
  if (queryIndex === -1) {
    return { route: normalizeRoute(target), search: "" };
  }
  return parseLocation(target.slice(0, queryIndex), target.slice(queryIndex));
}

function formatLocation(loc: AppLocation): string {
  return `${loc.route}${loc.search}`;
}

export function App() {
  const [location, setLocation] = useState<AppLocation>(() =>
    parseLocation(window.location.pathname, window.location.search),
  );
  const [isRouteDirty, setIsRouteDirty] = useState(false);
  const [pendingLocation, setPendingLocation] = useState<AppLocation | null>(
    null,
  );
  const locationRef = useRef<AppLocation>(location);
  const isRouteDirtyRef = useRef<boolean>(isRouteDirty);

  useEffect(() => {
    locationRef.current = location;
  }, [location]);

  useEffect(() => {
    isRouteDirtyRef.current = isRouteDirty;
  }, [isRouteDirty]);

  useEffect(() => {
    document.title = ROUTE_TITLES[location.route];
  }, [location.route]);

  useEffect(() => {
    const handlePopState = (): void => {
      const targetLoc = parseLocation(
        window.location.pathname,
        window.location.search,
      );
      if (formatLocation(targetLoc) === formatLocation(locationRef.current)) {
        return;
      }
      if (isRouteDirtyRef.current) {
        window.history.pushState(null, "", formatLocation(locationRef.current));
        setPendingLocation(targetLoc);
        return;
      }
      setIsRouteDirty(false);
      setPendingLocation(null);
      setLocation(targetLoc);
    };
    window.addEventListener("popstate", handlePopState);
    return () => {
      window.removeEventListener("popstate", handlePopState);
    };
  }, []);

  useEffect(() => {
    if (!isRouteDirty) {
      return;
    }
    const handleBeforeUnload = (event: BeforeUnloadEvent): void => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, [isRouteDirty]);

  const performNavigate = useCallback((nextLoc: AppLocation) => {
    setIsRouteDirty(false);
    setPendingLocation(null);
    const nextHref = formatLocation(nextLoc);
    const currentHref = `${window.location.pathname}${window.location.search}`;
    if (currentHref !== nextHref) {
      window.history.pushState(null, "", nextHref);
    }
    setLocation(nextLoc);
  }, []);

  const handleNavigate = useCallback(
    (target: AppNavigateTarget) => {
      const nextLoc = parseNavigateTarget(target);
      if (formatLocation(nextLoc) === formatLocation(location)) {
        return;
      }
      if (isRouteDirty) {
        setPendingLocation(nextLoc);
        return;
      }
      performNavigate(nextLoc);
    },
    [location, isRouteDirty, performNavigate],
  );

  const zoneCameraParam = useMemo(() => {
    if (location.route !== "/zones" || !location.search) {
      return null;
    }
    const params = new URLSearchParams(location.search);
    const cam = params.get("camera")?.trim();
    return cam || null;
  }, [location.route, location.search]);

  const handleZoneCameraChange = useCallback((cameraId: string | null) => {
    setLocation((prev) => {
      if (prev.route !== "/zones") {
        return prev;
      }
      const nextSearch = cameraId
        ? `?camera=${encodeURIComponent(cameraId)}`
        : "";
      if (prev.search === nextSearch) {
        return prev;
      }
      const nextLoc: AppLocation = { route: "/zones", search: nextSearch };
      window.history.replaceState(null, "", formatLocation(nextLoc));
      return nextLoc;
    });
  }, []);

  let content = <LiveMonitorPage onNavigate={handleNavigate} />;
  switch (location.route) {
    case "/":
      content = <LiveMonitorPage onNavigate={handleNavigate} />;
      break;
    case "/zones":
      content = (
        <ZoneEditorPage
          initialCameraId={zoneCameraParam}
          onCameraChange={handleZoneCameraChange}
          onNavigate={handleNavigate}
          onDirtyChange={setIsRouteDirty}
        />
      );
      break;
    case "/violations":
      content = <ViolationsPage />;
      break;
    case "/health":
      content = (
        <SystemHealthPage
          onNavigate={handleNavigate}
          onDirtyChange={setIsRouteDirty}
        />
      );
      break;
  }

  return (
    <AppShell currentRoute={location.route} onNavigate={handleNavigate}>
      <ErrorBoundary
        resetKey={location.route}
        onNavigateHome={
          location.route !== "/"
            ? () => {
                performNavigate({ route: "/", search: "" });
              }
            : undefined
        }
      >
        <Suspense
          fallback={
            <StatePanel
              variant="loading"
              title="Đang tải màn hình…"
              description="Vui lòng chờ trong giây lát."
            />
          }
        >
          {content}
        </Suspense>
      </ErrorBoundary>

      <ConfirmDialog
        open={pendingLocation !== null}
        title="Rời khỏi trang hiện tại?"
        message="Bạn có thay đổi chưa được lưu. Nếu rời khỏi trang, các thay đổi này sẽ bị hủy bỏ."
        confirmLabel="Rời trang"
        cancelLabel="Ở lại"
        danger
        onCancel={() => {
          setPendingLocation(null);
        }}
        onConfirm={() => {
          if (pendingLocation !== null) {
            performNavigate(pendingLocation);
          }
        }}
      />
    </AppShell>
  );
}
