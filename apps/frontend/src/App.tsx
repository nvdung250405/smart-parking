import { useCallback, useEffect, useState } from "react";
import { AppShell, type AppRoute } from "./components/AppShell";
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

  useEffect(() => {
    document.title = ROUTE_TITLES[route];
  }, [route]);

  useEffect(() => {
    const handlePopState = (): void => {
      setRoute(normalizeRoute(window.location.pathname));
    };
    window.addEventListener("popstate", handlePopState);
    return () => {
      window.removeEventListener("popstate", handlePopState);
    };
  }, []);

  const handleNavigate = useCallback((nextRoute: AppRoute) => {
    if (window.location.pathname !== nextRoute) {
      window.history.pushState(null, "", nextRoute);
    }
    setRoute(nextRoute);
  }, []);

  let content = <LiveMonitorPage onNavigate={handleNavigate} />;
  switch (route) {
    case "/":
      content = <LiveMonitorPage onNavigate={handleNavigate} />;
      break;
    case "/zones":
      content = <ZoneEditorPage onNavigate={handleNavigate} />;
      break;
    case "/violations":
      content = <ViolationsPage />;
      break;
    case "/health":
      content = <SystemHealthPage onNavigate={handleNavigate} />;
      break;
  }

  return (
    <AppShell currentRoute={route} onNavigate={handleNavigate}>
      {content}
    </AppShell>
  );
}
