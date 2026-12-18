import React from "react";
import { NavLink, useLocation, Link } from "react-router-dom";
import {
  LayoutDashboard,
  FolderKanban,
  Upload,
  FileSearch,
  ShieldCheck,
  Cpu,
  Compass,
  Table2,
  ClipboardCheck,
  Settings,
  PanelLeftClose,
  PanelLeftOpen,
  Bell,
  LogOut,
  Menu,
  X,
  ChevronRight,
  DraftingCompass,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { ProjectSelector } from "@/components/common/ProjectSelector";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { useAuthStore } from "@/stores/authStore";
import { authService } from "@/services/authService";

const NAV_ITEMS = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard },
  { to: "/projects", label: "Projects", icon: FolderKanban },
  { to: "/documents", label: "Document Upload", icon: Upload },
  { to: "/analysis", label: "Document Analysis", icon: FileSearch },
  { to: "/validation", label: "Completeness & Validation", icon: ShieldCheck },
  { to: "/processing", label: "AI Processing", icon: Cpu },
  { to: "/cad-generation", label: "CAD Generation", icon: Compass },
  { to: "/schedules", label: "BBS & Schedules", icon: Table2 },
  { to: "/review", label: "Review & Approval", icon: ClipboardCheck },
  { to: "/settings", label: "Settings", icon: Settings },
];

const ROUTE_LABELS: Record<string, string> = {
  "": "Dashboard",
  projects: "Projects",
  documents: "Document Upload",
  analysis: "Document Analysis",
  validation: "Completeness & Validation",
  processing: "AI Processing Workspace",
  "cad-generation": "CAD Generation",
  schedules: "BBS & Schedules",
  review: "Review & Approval",
  settings: "Settings",
};

export function AppShell({ children }: { children: React.ReactNode }) {
  const {
    sidebarCollapsed,
    toggleSidebar,
    mobileNavOpen,
    setMobileNavOpen,
    notifications,
    markAllNotificationsRead,
  } = useWorkspaceStore();
  const { user, refreshToken, logout } = useAuthStore();
  const [notifOpen, setNotifOpen] = React.useState(false);
  const location = useLocation();

  const unreadCount = notifications.filter((n) => !n.read).length;

  const segments = location.pathname.split("/").filter(Boolean);
  const breadcrumbLabel =
    segments.length === 0 ? "Dashboard" : ROUTE_LABELS[segments[0]] ?? segments[0];

  const handleLogout = async () => {
    try {
      await authService.logout(refreshToken);
    } catch {
      // clear local session regardless
    } finally {
      logout();
    }
  };

  const renderNavLinks = (onClick?: () => void) => (
    <nav className="flex-1 space-y-1 overflow-y-auto px-2 py-3" aria-label="Main Navigation">
      {NAV_ITEMS.map((item) => {
        const Icon = item.icon;
        return (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.to === "/"}
            onClick={onClick}
            className={({ isActive }) =>
              cn(
                "flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors",
                isActive
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground",
                sidebarCollapsed && "justify-center px-2"
              )
            }
            title={sidebarCollapsed ? item.label : undefined}
          >
            <Icon className="h-4 w-4 shrink-0" />
            {!sidebarCollapsed && <span className="truncate">{item.label}</span>}
          </NavLink>
        );
      })}
    </nav>
  );

  return (
    <div className="flex h-screen overflow-hidden bg-background text-foreground">
      {/* Desktop Sidebar */}
      <aside
        className={cn(
          "hidden h-full shrink-0 border-r bg-card transition-all duration-200 lg:flex lg:flex-col",
          sidebarCollapsed ? "w-16" : "w-64"
        )}
      >
        <div className="flex h-14 items-center justify-between border-b px-3">
          {!sidebarCollapsed && (
            <Link to="/" className="flex items-center gap-2 font-semibold text-sm">
              <DraftingCompass className="h-5 w-5 text-primary" />
              <span>StructCAD AI</span>
            </Link>
          )}
          <Button
            variant="ghost"
            size="icon"
            onClick={toggleSidebar}
            aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {sidebarCollapsed ? (
              <PanelLeftOpen className="h-4 w-4" />
            ) : (
              <PanelLeftClose className="h-4 w-4" />
            )}
          </Button>
        </div>

        {renderNavLinks()}

        <div className="border-t p-3">
          {!sidebarCollapsed && user && (
            <div className="mb-2 rounded-md bg-muted/60 px-2.5 py-2 text-xs">
              <div className="truncate font-medium text-foreground">{user.full_name}</div>
              <div className="truncate text-muted-foreground">{user.email}</div>
            </div>
          )}
          <Button
            variant="ghost"
            size={sidebarCollapsed ? "icon" : "sm"}
            className="w-full justify-start text-muted-foreground hover:text-foreground"
            onClick={handleLogout}
          >
            <LogOut className="h-4 w-4 shrink-0" />
            {!sidebarCollapsed && <span>Sign out</span>}
          </Button>
        </div>
      </aside>

      {/* Mobile Drawer */}
      {mobileNavOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/40"
            onClick={() => setMobileNavOpen(false)}
          />
          <aside className="relative z-10 flex w-64 flex-col border-r bg-card">
            <div className="flex h-14 items-center justify-between border-b px-4">
              <div className="flex items-center gap-2 font-semibold text-sm">
                <DraftingCompass className="h-5 w-5 text-primary" />
                <span>StructCAD AI</span>
              </div>
              <Button
                variant="ghost"
                size="icon"
                onClick={() => setMobileNavOpen(false)}
                aria-label="Close navigation"
              >
                <X className="h-4 w-4" />
              </Button>
            </div>
            {renderNavLinks(() => setMobileNavOpen(false))}
          </aside>
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex h-full min-w-0 flex-1 flex-col overflow-hidden">
        <header className="z-30 flex h-14 shrink-0 items-center justify-between border-b bg-card/95 px-4 backdrop-blur">
          <div className="flex items-center gap-3 min-w-0">
            <Button
              variant="ghost"
              size="icon"
              className="lg:hidden"
              onClick={() => setMobileNavOpen(true)}
              aria-label="Open navigation"
            >
              <Menu className="h-5 w-5" />
            </Button>
            <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <Link to="/" className="hover:text-foreground">
                Workspace
              </Link>
              <ChevronRight className="h-3.5 w-3.5" />
              <span className="font-medium text-foreground truncate">{breadcrumbLabel}</span>
            </nav>
          </div>

          <div className="flex items-center gap-3">
            <ProjectSelector />
            <div className="relative">
              <Button
                variant="outline"
                size="icon"
                aria-label="Notifications"
                onClick={() => {
                  setNotifOpen((prev) => !prev);
                  markAllNotificationsRead();
                }}
              >
                <Bell className="h-4 w-4" />
                {unreadCount > 0 && (
                  <span className="absolute -right-1 -top-1 flex h-4 w-4 items-center justify-center rounded-full bg-destructive text-[10px] font-bold text-destructive-foreground">
                    {unreadCount}
                  </span>
                )}
              </Button>
              {notifOpen && (
                <div className="absolute right-0 mt-2 w-80 rounded-md border bg-card p-3 shadow-lg z-50">
                  <div className="mb-2 flex items-center justify-between border-b pb-2">
                    <span className="text-xs font-semibold">Workspace Notifications</span>
                    <button
                      type="button"
                      className="text-xs text-muted-foreground hover:text-foreground"
                      onClick={() => setNotifOpen(false)}
                    >
                      Close
                    </button>
                  </div>
                  {notifications.length === 0 ? (
                    <p className="py-4 text-center text-xs text-muted-foreground">
                      No recent notifications.
                    </p>
                  ) : (
                    <ul className="max-h-64 space-y-2 overflow-y-auto">
                      {notifications.map((n) => (
                        <li key={n.id} className="rounded border bg-muted/30 p-2 text-xs">
                          <div className="font-medium text-foreground">{n.title}</div>
                          <div className="text-muted-foreground">{n.description}</div>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>
            <Link
              to="/settings"
              className="hidden items-center gap-2 rounded-md border px-2.5 py-1 text-xs font-medium hover:bg-muted sm:flex"
            >
              <span className="h-2 w-2 rounded-full bg-emerald-500" />
              <span>{user?.role?.replace("_", " ") ?? "Engineer"}</span>
            </Link>
          </div>
        </header>

        <div className="flex-1 overflow-y-auto">
          <main className="mx-auto w-full max-w-[1440px] p-4 md:p-6">
            {children}
          </main>
        </div>
      </div>
    </div>
  );
}
