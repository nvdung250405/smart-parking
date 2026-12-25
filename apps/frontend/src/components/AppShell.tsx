import type { ReactNode } from "react";

export type AppRoute = "/" | "/zones" | "/violations" | "/health";

interface NavItem {
  route: AppRoute;
  label: string;
  symbol: string;
}

const NAV_ITEMS: readonly NavItem[] = [
  { route: "/", label: "Giám sát trực tiếp", symbol: "▣" },
  { route: "/zones", label: "Thiết kế vùng", symbol: "◇" },
  { route: "/violations", label: "Vi phạm đỗ sai", symbol: "!" },
  { route: "/health", label: "Camera & Hệ thống", symbol: "⚙" },
];

export interface AppShellProps {
  currentRoute: AppRoute;
  onNavigate: (route: AppRoute) => void;
  children: ReactNode;
}

export function AppShell({ currentRoute, onNavigate, children }: AppShellProps) {
  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link">
        Bỏ qua tới nội dung chính
      </a>
      <aside className="app-sidebar" aria-label="Điều hướng chính">
        <div className="app-brand">
          <span className="app-brand__title">Smart Parking</span>
          <span className="app-brand__subtitle">Giám sát bãi đỗ cục bộ</span>
        </div>
        <nav className="app-nav" aria-label="Các màn hình">
          {NAV_ITEMS.map((item) => {
            const isCurrent = item.route === currentRoute;
            return (
              <a
                key={item.route}
                href={item.route}
                className="app-nav__link"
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
                  onNavigate(item.route);
                }}
              >
                <span className="app-nav__symbol" aria-hidden="true">
                  {item.symbol}
                </span>
                <span>{item.label}</span>
              </a>
            );
          })}
        </nav>
      </aside>
      <main className="app-main" id="main-content" tabIndex={-1}>
        {children}
      </main>
    </div>
  );
}
