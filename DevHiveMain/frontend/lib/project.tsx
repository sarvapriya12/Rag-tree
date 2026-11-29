"use client";

import { createContext, useContext } from "react";
import type { Project, Repository, Role } from "@/types";

export type ProjectState = {
  project: Project;
  repositories: Repository[];
  roles: Role[];
  reload: () => Promise<void>;
  /** Whether the signed-in person holds a permission here (the owner holds all). */
  can: (permission: string) => boolean;
};

export const ProjectContext = createContext<ProjectState | null>(null);

export function useProject(): ProjectState {
  const value = useContext(ProjectContext);
  if (!value) throw new Error("useProject must be used inside a workspace page");
  return value;
}
