"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { useApp } from "@/lib/app";
import { useAction } from "@/lib/notify";
import { KEYS, read } from "@/lib/storage";
import { Loading } from "@/components/common/Status";
import PageFrame from "@/components/shell/PageFrame";

/** "/" sends people where they were: the sign-in return trips, then their last workspace, else a first-run welcome. */
export default function Home() {
  const { projects, createProject } = useApp();
  const router = useRouter();
  const params = useSearchParams();
  const [name, setName] = useState("");
  const { busy, run } = useAction();

  useEffect(() => {
    // Returning from GitHub or Google linking: these pages used to live on "/".
    if (params.get("github") || params.get("github_error") || params.get("account")) {
      router.replace(`/account?${params.toString()}`);
      return;
    }
    if (projects && projects.length) {
      const last = read(KEYS.lastWorkspace);
      router.replace(`/w/${projects.find(p => p.id === last)?.id ?? projects[0].id}`);
    }
  }, [projects, params, router]);

  async function create(event: FormEvent) {
    event.preventDefault();
    await run(() => createProject(name.trim()), "Workspace created.");
  }

  const waiting = !projects || projects.length > 0;
  return <PageFrame page="overview" title="Welcome" titleHidden documentTitle={["Welcome"]}>
    {waiting ? <Loading label="Loading your workspaces…" /> : <section className="empty-welcome">
      <h2>Your engineering home starts here.</h2>
      <p>A workspace holds the repositories your team works on. Create one, add a repository, and ask questions about the code with answers that cite the exact file and line.</p>
      <form className="inline-form" onSubmit={create}>
        <input aria-label="Workspace name" placeholder="Workspace name, for example Payments" value={name}
          onChange={event => setName(event.target.value)} required minLength={2} />
        <button className="button button-primary" disabled={busy}>Create workspace</button>
      </form>
    </section>}
  </PageFrame>;
}
