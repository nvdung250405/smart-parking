import { useCallback, useEffect, useRef, useState } from "react";
import { AppShell, type AppRoute } from "./components/AppShell";
import { ConfirmDialog } from "./components/ConfirmDialog";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { LiveMonitorPage } from "./features/live-monitor/LiveMonitorPage";
import { SystemHealthPage } from "./features/system-health/SystemHealthPage";
import { ViolationsPage } from "./features/violations/ViolationsPage";
import { ZoneEditorPage } from "./features/zone-editor/ZoneEditorPage";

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

export function App() {
  const [route, setRoute] = useState<AppRoute>(() =>
    normalizeRoute(window.location.pathname),
  );
  const [isRouteDirty, setIsRouteDirty] = useState(false);
  const [pendingRoute, setPendingRoute] = useState<AppRoute | null>(null);
  const routeRef = useRef<AppRoute>(route);
  routeRef.current = route;
  const isRouteDirtyRef = useRef<boolean>(isRouteDirty);
  isRouteDirtyRef.current = isRouteDirty;

  useEffect(() => {
    document.title = ROUTE_TITLES[route];
  }, [route]);

  useEffect(() => {
    const handlePopState = (): void => {
      const targetRoute = normalizeRoute(window.location.pathname);
      if (targetRoute === routeRef.current) {
        return;
      }
      if (isRouteDirtyRef.current) {
        window.history.pushState(null, "", routeRef.current);
        setPendingRoute(targetRoute);
        return;
      }
      setIsRouteDirty(false);
      setPendingRoute(null);
      setRoute(targetRoute);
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

  const performNavigate = useCallback((nextRoute: AppRoute) => {
    setIsRouteDirty(false);
    setPendingRoute(null);
    if (window.location.pathname !== nextRoute) {
      window.history.pushState(null, "", nextRoute);
    }
    setRoute(nextRoute);
  }, []);

  const handleNavigate = useCallback(
    (nextRoute: AppRoute) => {
      if (nextRoute === route) {
        return;
      }
      if (isRouteDirty) {
        setPendingRoute(nextRoute);
        return;
      }
      performNavigate(nextRoute);
    },
    [route, isRouteDirty, performNavigate],
  );

  let content = <LiveMonitorPage onNavigate={handleNavigate} />;
  switch (route) {
    case "/":
      content = <LiveMonitorPage onNavigate={handleNavigate} />;
      break;
    case "/zones":
      content = (
        <ZoneEditorPage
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
    <AppShell currentRoute={route} onNavigate={handleNavigate}>
      <ErrorBoundary
        resetKey={route}
        onNavigateHome={
          route !== "/"
            ? () => {
                performNavigate("/");
              }
            : undefined
        }
      >
        {content}
      </ErrorBoundary>

      <ConfirmDialog
        open={pendingRoute !== null}
        title="Rời khỏi trang hiện tại?"
        message="Bạn có thay đổi chưa được lưu. Nếu rời khỏi trang, các thay đổi này sẽ bị hủy bỏ."
        confirmLabel="Rời trang"
        cancelLabel="Ở lại"
        danger
        onCancel={() => {
          setPendingRoute(null);
        }}
        onConfirm={() => {
          if (pendingRoute !== null) {
            performNavigate(pendingRoute);
          }
        }}
      />
    </AppShell>
  );
}
