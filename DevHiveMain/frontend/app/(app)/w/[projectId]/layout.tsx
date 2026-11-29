import ProjectFrame from "@/components/project/ProjectFrame";

export default function WorkspaceLayout({ children }: { children: React.ReactNode }) {
  return <ProjectFrame>{children}</ProjectFrame>;
}
