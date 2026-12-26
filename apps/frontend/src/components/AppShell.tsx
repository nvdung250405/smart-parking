import {
  AlertTriangle,
  LayoutGrid,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  ParkingSquare,
  Pentagon,
  Settings,
  Sun,
} from "lucide-react";
import { useEffect, useState, type ComponentType, type ReactNode } from "react";

export type AppRoute = "/" | "/zones" | "/violations" | "/health";
export type AppNavigateTarget = AppRoute | `${AppRoute}?${string}`;
export type ThemeMode = "light" | "dark";

const THEME_STORAGE_KEY = "smart-parking-theme";
const SIDEBAR_STORAGE_KEY = "smart-parking-sidebar-collapsed";

interface NavItem {
  route: AppRoute;
  label: string;
  Icon: ComponentType<{ size?: number; "aria-hidden"?: boolean }>;
}

const NAV_ITEMS: readonly NavItem[] = [
  { route: "/", label: "Giám sát trực tiếp", Icon: LayoutGrid },
  { route: "/zones", label: "Thiết kế vùng", Icon: Pentagon },
  { route: "/violations", label: "Vi phạm đỗ sai", Icon: AlertTriangle },
  { route: "/health", label: "Camera & Hệ thống", Icon: Settings },
];

function readInitialTheme(): ThemeMode {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (stored === "dark" || stored === "light") {
      return stored;
    }
  } catch {
    // Ignore storage access errors in restricted environments.
  }
  if (
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches
  ) {
    return "dark";
  }
  return "light";
}

function readInitialSidebarCollapsed(): boolean {
  try {
    return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

export interface AppShellProps {
  currentRoute: AppRoute;
  onNavigate: (target: AppNavigateTarget) => void;
  openViolationsCount?: number | undefined;
  children: ReactNode;
}

export function AppShell({
  currentRoute,
  onNavigate,
  openViolationsCount = 0,
  children,
}: AppShellProps) {
  const [theme, setTheme] = useState<ThemeMode>(readInitialTheme);
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(
    readInitialSidebarCollapsed,
  );

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  const handleToggleTheme = (): void => {
    setTheme((prev) => {
      const next: ThemeMode = prev === "dark" ? "light" : "dark";
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, next);
      } catch {
        // Ignore storage write errors.
      }
      return next;
    });
  };

  const handleToggleSidebar = (): void => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(next));
      } catch {
        // Ignore storage write errors.
      }
      return next;
    });
  };

  const isDark = theme === "dark";

  return (
    <div
      className={`app-shell${sidebarCollapsed ? " app-shell--collapsed" : ""}`}
    >
      <a href="#main-content" className="skip-link">
        Bỏ qua tới nội dung chính
      </a>
      <aside className="app-sidebar" aria-label="Điều hướng chính">
        <div className="app-brand" title="Smart Parking — Giám sát bãi đỗ cục bộ">
          <span className="app-brand__icon" aria-hidden="true">
            <ParkingSquare size={18} aria-hidden />
          </span>
          <div className="app-brand__text">
            <span className="app-brand__title">Smart Parking</span>
            <span className="app-brand__subtitle">Giám sát bãi đỗ cục bộ</span>
          </div>
        </div>

        <nav className="app-nav" aria-label="Các màn hình">
          {NAV_ITEMS.map(({ route, label, Icon }) => {
            const isCurrent = route === currentRoute;
            const showBadge = route === "/violations" && openViolationsCount > 0;
            const badgeText =
              openViolationsCount > 99 ? "99+" : String(openViolationsCount);
            return (
              <a
                key={route}
                href={route}
                className="app-nav__link"
                title={
                  showBadge
                    ? `${label} (${openViolationsCount} đang mở)`
                    : label
                }
                aria-current={isCurrent ? "page" : undefined}
                onClick={(event) => {
                  if (
                    event.metaKey ||
                    event.ctrlKey ||
                    event.shiftKey ||
                    event.altKey ||
                    event.button !== 0
                  ) {
                    return;
                  }
                  event.preventDefault();
                  onNavigate(route);
                }}
              >
                <span className="app-nav__symbol" aria-hidden="true">
                  <Icon size={18} aria-hidden />
                </span>
                <span className="app-nav__label">{label}</span>
                {showBadge ? (
                  <span
                    className="app-nav__badge tabular-nums"
                    data-testid="nav-open-violations-badge"
                    aria-label={`${openViolationsCount} vi phạm đang mở`}
                  >
                    {badgeText}
                  </span>
                ) : null}
              </a>
            );
          })}
        </nav>

        <div className="app-sidebar__footer">
          <button
            type="button"
            className="app-sidebar__control"
            aria-pressed={isDark}
            aria-label={isDark ? "Chuyển sang chế độ sáng" : "Chuyển sang chế độ tối"}
            title={isDark ? "Chế độ sáng" : "Chế độ tối"}
            onClick={handleToggleTheme}
          >
            <span className="app-nav__symbol" aria-hidden="true">
              {isDark ? <Sun size={16} aria-hidden /> : <Moon size={16} aria-hidden />}
            </span>
            <span className="app-sidebar__control-label">
              {isDark ? "Chế độ sáng" : "Chế độ tối"}
            </span>
          </button>

          <button
            type="button"
            className="app-sidebar__control app-sidebar__control--collapse"
            aria-expanded={!sidebarCollapsed}
            aria-label={
              sidebarCollapsed
                ? "Mở rộng thanh điều hướng"
                : "Thu gọn thanh điều hướng"
            }
            title={sidebarCollapsed ? "Mở rộng" : "Thu gọn"}
            onClick={handleToggleSidebar}
          >
            <span className="app-nav__symbol" aria-hidden="true">
              {sidebarCollapsed ? (
                <PanelLeftOpen size={16} aria-hidden />
              ) : (
                <PanelLeftClose size={16} aria-hidden />
              )}
            </span>
            <span className="app-sidebar__control-label">
              {sidebarCollapsed ? "Mở rộng" : "Thu gọn"}
            </span>
          </button>
        </div>
      </aside>
      <main className="app-main" id="main-content" tabIndex={-1}>
        {children}
      </main>
    </div>
  );
}
