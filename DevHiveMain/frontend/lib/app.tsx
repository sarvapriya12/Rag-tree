"use client";

import { createContext, useContext } from "react";
import type { Project, User } from "@/types";

export type AppState = {
  user: User;
  refreshUser: () => Promise<void>;
  /** null until the first load finishes */
  projects: Project[] | null;
  reloadProjects: () => Promise<Project[]>;
  createProject: (name: string) => Promise<Project | undefined>;
  signOut: () => Promise<void>;
};

export const AppContext = createContext<AppState | null>(null);

export function useApp(): AppState {
  const value = useContext(AppContext);
  if (!value) throw new Error("useApp must be used inside the app shell");
  return value;
}
