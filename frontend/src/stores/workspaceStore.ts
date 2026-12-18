import { create } from "zustand";
import { persist } from "zustand/middleware";

interface NotificationItem {
  id: string;
  title: string;
  description: string;
  level: "info" | "warning" | "error" | "success";
  read: boolean;
  createdAt: string;
}

interface WorkspaceState {
  sidebarCollapsed: boolean;
  mobileNavOpen: boolean;
  activeProjectId: string | null;
  notifications: NotificationItem[];
  toggleSidebar: () => void;
  setMobileNavOpen: (open: boolean) => void;
  setActiveProjectId: (projectId: string | null) => void;
  addNotification: (n: Omit<NotificationItem, "id" | "read" | "createdAt">) => void;
  markAllNotificationsRead: () => void;
}

export const useWorkspaceStore = create<WorkspaceState>()(
  persist(
    (set) => ({
      sidebarCollapsed: false,
      mobileNavOpen: false,
      activeProjectId: null,
      notifications: [],
      toggleSidebar: () =>
        set((state) => ({ sidebarCollapsed: !state.sidebarCollapsed })),
      setMobileNavOpen: (mobileNavOpen) => set({ mobileNavOpen }),
      setActiveProjectId: (activeProjectId) => set({ activeProjectId }),
      addNotification: (n) =>
        set((state) => ({
          notifications: [
            {
              ...n,
              id: crypto.randomUUID(),
              read: false,
              createdAt: new Date().toISOString(),
            },
            ...state.notifications.slice(0, 19),
          ],
        })),
      markAllNotificationsRead: () =>
        set((state) => ({
          notifications: state.notifications.map((item) => ({
            ...item,
            read: true,
          })),
        })),
    }),
    {
      name: "structcad-workspace",
      partialize: (state) => ({
        sidebarCollapsed: state.sidebarCollapsed,
        activeProjectId: state.activeProjectId,
      }),
    }
  )
);
