"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { AppContext, type AppState } from "@/lib/app";
import { DrawerProvider } from "@/lib/drawer";
import { NotifyProvider } from "@/lib/notify";
import { supabaseBrowser } from "@/lib/supabase-browser";
import Header from "@/components/shell/Header";
import RouteFocus from "@/components/shell/RouteFocus";
import type { Project, User } from "@/types";

/** Header, then the page. Each page renders its own `<main id="main">` through PageFrame, below the context bar. */
function Shell({ children }: { children: ReactNode }) {
  return <DrawerProvider>
    <div className="app-shell">
      <a className="skip-link" href="#main">Skip to content</a>
      <Header />
      <RouteFocus />
      {children}
    </div>
  </DrawerProvider>;
}

export default function AppShell({ user: initial, children }: { user: User; children: ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState(initial);
  const [projects, setProjects] = useState<Project[] | null>(null);

  const reloadProjects = useCallback(async () => {
    const rows = await api<Project[]>("/projects");
    setProjects(rows);
    return rows;
  }, []);
  useEffect(() => { reloadProjects().catch(() => setProjects([])); }, [reloadProjects]);

  const refreshUser = useCallback(async () => {
    try { setUser(await api<User>("/auth/me")); } catch { /* keep the last known account */ }
  }, []);
  const createProject = useCallback(async (name: string) => {
    const created = await api<Project>("/projects", "POST", { name });
    await reloadProjects();
    router.push(`/w/${created.id}`);
    return created;
  }, [reloadProjects, router]);
  const signOut = useCallback(async () => {
    await supabaseBrowser()?.auth.signOut().catch(() => undefined);
    await fetch("/api/session/logout", { method: "POST" });
    window.location.assign("/login");
  }, []);

  const value = useMemo<AppState>(() => ({ user, refreshUser, projects, reloadProjects, createProject, signOut }),
    [user, refreshUser, projects, reloadProjects, createProject, signOut]);
  return <NotifyProvider>
    <AppContext.Provider value={value}>
      <Shell>{children}</Shell>
    </AppContext.Provider>
  </NotifyProvider>;
}
