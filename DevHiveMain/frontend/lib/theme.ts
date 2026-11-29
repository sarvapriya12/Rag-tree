"use client";

import { useCallback, useSyncExternalStore } from "react";
import { THEME_KEY } from "@/lib/theme-boot";

export type ThemeMode = "system" | "light" | "dark";
export const MODES: { key: ThemeMode; label: string }[] = [
  { key: "system", label: "Match system" }, { key: "light", label: "Light" }, { key: "dark", label: "Dark" },
];

function readMode(): ThemeMode {
  try { const saved = localStorage.getItem(THEME_KEY); return saved === "light" || saved === "dark" ? saved : "system"; }
  catch { return "system"; }
}

function resolve(mode: ThemeMode): "light" | "dark" {
  if (mode !== "system") return mode;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

/** Sets what the stylesheet reads: data-theme is always "light" or "dark"; data-theme-mode is the person's choice. */
export function applyTheme(mode: ThemeMode) {
  const root = document.documentElement;
  root.dataset.theme = resolve(mode);
  root.dataset.themeMode = mode;
}

function subscribe(notify: () => void) {
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  // "Match system" must follow the operating system while the page is open.
  const onSystem = () => { if (readMode() === "system") applyTheme("system"); };
  // A choice made in another tab changes this page too, not only the toggle's label.
  const onStorage = (event: StorageEvent) => {
    if (event.key === THEME_KEY || event.key === null) { applyTheme(readMode()); notify(); }
  };
  media.addEventListener("change", onSystem);
  window.addEventListener("devhive-theme", notify);
  window.addEventListener("storage", onStorage);
  return () => {
    media.removeEventListener("change", onSystem);
    window.removeEventListener("devhive-theme", notify);
    window.removeEventListener("storage", onStorage);
  };
}

/** The person's choice, and a setter that saves it and applies it everywhere on the page at once. */
export function useThemeMode(): [ThemeMode, (mode: ThemeMode) => void] {
  // The server cannot know the choice, so it renders "system"; the browser's real value replaces it right after hydration.
  const mode = useSyncExternalStore(subscribe, readMode, () => "system" as ThemeMode);
  const choose = useCallback((next: ThemeMode) => {
    try { if (next === "system") localStorage.removeItem(THEME_KEY); else localStorage.setItem(THEME_KEY, next); }
    catch { /* storage can be blocked; the choice then lasts until reload */ }
    applyTheme(next);
    window.dispatchEvent(new Event("devhive-theme"));
  }, []);
  return [mode, choose];
}
