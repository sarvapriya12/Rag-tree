"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from "react";
import { drawerKey, read, write } from "@/lib/storage";

export type PageKey = "overview" | "ask" | "guide" | "history" | "timeline" | "people" | "how" | "account";

/** At this width and wider the drawer sits beside the page; below it, it is a sheet over the page. */
export const DRAWER_DOCK_QUERY = "(min-width: 1100px)";

type Registered = { page: PageKey; label: string; defaultOpen: boolean; available: boolean };
type OpenMap = Partial<Record<PageKey, boolean>>;
type DrawerState = {
  registered: Registered | null;
  register: (value: Registered | null) => void;
  docked: boolean;
  /** Remembered open state per page (docked mode), filled from storage when a page registers. */
  dockedOpen: OpenMap;
  /** The sheet is open for these pages (overlay mode). Never saved. */
  overlayOpen: OpenMap;
  setOpen: (page: PageKey, open: boolean, remember: boolean) => void;
};

const DrawerContext = createContext<DrawerState | null>(null);

function subscribeDock(notify: () => void) {
  const media = window.matchMedia(DRAWER_DOCK_QUERY);
  media.addEventListener("change", notify);
  return () => media.removeEventListener("change", notify);
}

/** Owned by AppShell. Holds the drawer of whichever page is showing, so the header toggle can control it. */
export function DrawerProvider({ children }: { children: ReactNode }) {
  const docked = useSyncExternalStore(subscribeDock, () => window.matchMedia(DRAWER_DOCK_QUERY).matches, () => false);
  const [registered, register] = useState<Registered | null>(null);
  const [dockedOpen, setDockedOpen] = useState<OpenMap>({});
  const [overlayOpen, setOverlayOpen] = useState<OpenMap>({});
  const page = registered?.page;

  // The sheet always starts closed, also after the window is resized across the docking width.
  useEffect(() => { setOverlayOpen({}); }, [docked]);
  useEffect(() => {
    if (!page) return;
    const saved = read(drawerKey(page));
    // A choice already made in this visit (for example a `?panel=` link that opened it) is not overwritten.
    if (saved === "1" || saved === "0") setDockedOpen(current => (page in current ? current : { ...current, [page]: saved === "1" }));
  }, [page]);

  const setOpen = useCallback((target: PageKey, open: boolean, remember: boolean) => {
    if (!docked) { setOverlayOpen(current => ({ ...current, [target]: open })); return; }
    setDockedOpen(current => ({ ...current, [target]: open }));
    if (remember) write(drawerKey(target), open ? "1" : "0");
  }, [docked]);

  const value = useMemo<DrawerState>(() => ({ registered, register, docked, dockedOpen, overlayOpen, setOpen }),
    [registered, docked, dockedOpen, overlayOpen, setOpen]);
  return <DrawerContext.Provider value={value}>{children}</DrawerContext.Provider>;
}

function useDrawer(): DrawerState {
  const value = useContext(DrawerContext);
  if (!value) throw new Error("The drawer hooks must be used inside the app shell");
  return value;
}

function isOpen(state: DrawerState, page: PageKey, defaultOpen: boolean): boolean {
  return state.docked ? (state.dockedOpen[page] ?? defaultOpen) : Boolean(state.overlayOpen[page]);
}

/** Called by PageFrame: registers the current page's drawer so the header toggle controls it.
 *  `setOpen(open, false)` opens or closes without remembering the choice (used for `?panel=` links). */
export function usePageDrawer(page: PageKey, label: string, defaultOpen: boolean, available: boolean):
  { open: boolean; docked: boolean; setOpen: (open: boolean, remember?: boolean) => void } {
  const state = useDrawer();
  const { register, setOpen: set } = state;
  useEffect(() => {
    register({ page, label, defaultOpen, available });
    return () => register(null);
  }, [register, page, label, defaultOpen, available]);
  const setOpen = useCallback((open: boolean, remember = true) => set(page, open, remember), [set, page]);
  return { open: available && isOpen(state, page, defaultOpen), docked: state.docked, setOpen };
}

/** Used by the header toggle. */
export function useDrawerToggle(): { available: boolean; open: boolean; label: string; toggle: () => void } {
  const state = useDrawer();
  const { registered } = state;
  const available = Boolean(registered?.available);
  const open = available && registered ? isOpen(state, registered.page, registered.defaultOpen) : false;
  return { available, open, label: registered?.label ?? "",
    toggle: () => { if (registered) state.setOpen(registered.page, !open, true); } };
}
