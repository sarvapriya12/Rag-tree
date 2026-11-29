/** What each permission is called on screen. The raw names (write_tcc, create_repository…) are internal. */
const LABELS: Record<string, string> = {
  create_repository: "add repositories",
  sync_repository: "sync repositories",
  push: "push code",
  merge: "merge pull requests",
  write_tcc: "add commit notes",
  view_audit: "read the audit log",
  create_branch: "create branches",
  manage_members: "manage people",
  view_project: "view the project",
  view_repository: "view repositories",
  view_memory: "ask questions",
};

export function permissionLabel(name: string): string {
  return LABELS[name] ?? name.replaceAll("_", " ");
}
