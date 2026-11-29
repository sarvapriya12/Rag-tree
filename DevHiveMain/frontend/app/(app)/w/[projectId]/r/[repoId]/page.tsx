import { redirect } from "next/navigation";

const VIEWS: Record<string, string> = { guide: "guide", history: "history" };

// The old repository address kept the view in `?tab=`; each view now has its own address. The branch is kept.
export default async function Repository({ params, searchParams }: {
  params: Promise<{ projectId: string; repoId: string }>; searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { projectId, repoId } = await params;
  const { tab, branch } = await searchParams;
  const view = VIEWS[String(tab)] ?? "ask";
  const kept = typeof branch === "string" && branch ? `?branch=${encodeURIComponent(branch)}` : "";
  redirect(`/w/${projectId}/r/${repoId}/${view}${kept}`);
}
