import { Suspense } from "react";
import { redirect } from "next/navigation";
import { backendFetch } from "@/lib/backend";
import { getBrowserSession } from "@/lib/session";
import AppShell from "@/components/shell/AppShell";
import type { User } from "@/types";

// Every signed-in page lives under this layout: it checks the session once and provides the shell around them.
export default async function SignedIn({ children }: { children: React.ReactNode }) {
  const session = await getBrowserSession();
  if (!session) redirect("/login");
  let user: User;
  try {
    const response = await backendFetch("/auth/me", { headers: { Authorization: `Bearer ${session.token}` } });
    if (!response.ok) redirect("/login");
    user = await response.json();
  } catch (error) {
    if (error && typeof error === "object" && "digest" in error) throw error;
    return <main className="unavailable"><h1>DevHive is waiting for the API</h1>
      <p>Start the FastAPI backend, then refresh this page.</p></main>;
  }
  return <Suspense fallback={null}><AppShell user={user}>{children}</AppShell></Suspense>;
}
