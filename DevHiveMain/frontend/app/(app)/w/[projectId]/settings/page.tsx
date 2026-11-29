import { redirect } from "next/navigation";

// Settings is gone: its parts moved into the drawers of Overview and People. Old links land on the right one.
export default async function Settings({ params, searchParams }: {
  params: Promise<{ projectId: string }>; searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { projectId } = await params;
  const section = (await searchParams).section;
  const target: Record<string, string> = {
    repositories: `/w/${projectId}?panel=add-repository`, usage: `/w/${projectId}?panel=ai`,
    roles: `/w/${projectId}/people?panel=roles`, audit: `/w/${projectId}/people?panel=audit`,
  };
  redirect(target[String(section)] ?? `/w/${projectId}`);
}
