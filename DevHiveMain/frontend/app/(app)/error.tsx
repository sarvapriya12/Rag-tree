"use client";

import Link from "next/link";
import PageFrame from "@/components/shell/PageFrame";

/** A page that threw while rendering. The header stays, so the person can go elsewhere or try this page again. */
export default function PageError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return <PageFrame page="overview" title="Something went wrong on this page" documentTitle={["Something went wrong"]}>
    <section className="not-found">
      <p className="muted">Try the page again, or go back to the start.</p>
      <div className="not-found__actions">
        <button type="button" className="button button-primary" onClick={reset}>Try again</button>
        <Link href="/" className="button button-secondary">Go to DevHive</Link>
      </div>
    </section>
  </PageFrame>;
}
