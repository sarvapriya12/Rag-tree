"use client";

import { FormEvent, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Brand from "@/components/common/Brand";
import { GitHubMark, GoogleMark } from "@/components/common/ProviderIcons";
import ThemeToggle from "@/components/common/ThemeToggle";
import { startGitHubOAuth } from "@/lib/github-oauth";
import { startSupabaseSignIn } from "@/lib/supabase-browser";

type Providers = { github: boolean; google: boolean };

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [providers, setProviders] = useState<Providers | null>(null);

  useEffect(() => {
    // A failed GitHub sign-in comes back here with its reason in the address.
    const url = new URL(window.location.href);
    const reason = url.searchParams.get("error");
    if (reason) {
      setError(reason);
      url.searchParams.delete("error");
      window.history.replaceState(null, "", url.pathname + url.search);
    }
    fetch("/api/providers", { cache: "no-store" }).then(r => r.json()).then(setProviders)
      .catch(() => setProviders({ github: false, google: false }));
    // Someone who is already signed in has no use for this form: send them on.
    fetch("/api/backend/auth/me", { cache: "no-store" }).then(response => { if (response.ok) router.replace("/"); })
      .catch(() => undefined);
  }, [router]);

  async function oauth(provider: "github" | "google") {
    setError(""); setBusy(true);
    try {
      if (provider === "github") await startGitHubOAuth("login");
      else await startSupabaseSignIn("google");
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Sign-in failed. Please try again.");
      setBusy(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const response = await fetch(`/api/session/${mode}`, { method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(mode === "register" ? { name, email, password } : { email, password }) });
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Unable to sign in");
      window.location.assign("/");
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Something went wrong");
      setBusy(false);
    }
  }

  const anyProvider = Boolean(providers?.github || providers?.google);
  const creating = mode === "register";

  return <main className="auth-page">
    <div className="auth-theme"><ThemeToggle /></div>
    <section className="auth-intro">
      <Brand />
      <p className="auth-badge">CCTB · Codebase &amp; Decision Memory</p>
      <h1>Keep the reason behind every change.</h1>
      <p>DevHive reads your repositories and answers questions about them with the code, the commit and the person who changed it. Every claim links back to its source.</p>
      <div className="specimen-stage">
        <figure className="specimen">
          <figcaption>Example answer</figcaption>
          <p className="specimen__ask">How big is a chunk of code?</p>
          <p className="specimen__answer">About 25 lines or 900 characters, and neighbouring chunks share 3 lines so nothing is cut off at the edges <span className="cite-chip">S1</span></p>
          <div className="specimen__code" role="img" aria-label="backend/app/chunking.py, lines 7 to 9: TARGET_LINES = 25, MAX_CHARS = 900, OVERLAP = 3">
            <header>backend/app/chunking.py · lines 7–9</header>
            <div className="marked"><span className="ln">7</span>TARGET_LINES = 25</div>
            <div className="marked"><span className="ln">8</span>MAX_CHARS = 900</div>
            <div className="marked"><span className="ln">9</span>OVERLAP = 3</div>
          </div>
        </figure>
      </div>
    </section>

    <section className="auth-panel"><div className="auth-card">
      <h2>{creating ? "Create your account" : "Sign in"}</h2>
      <p className="muted">{creating ? "Use GitHub or Google, or an email and password." : "Welcome back. Pick up where you left off."}</p>

      {anyProvider && <>
        <div className="auth-providers">
          {providers?.github && <button type="button" className="button button-secondary" disabled={busy} onClick={() => oauth("github")}>
            <GitHubMark />Continue with GitHub</button>}
          {providers?.google && <button type="button" className="button button-secondary" disabled={busy} onClick={() => oauth("google")}>
            <GoogleMark />Continue with Google</button>}
        </div>
        {error && <p className="error auth-error" role="alert">{error}</p>}
        <p className="auth-or">or use your email</p>
      </>}

      <form onSubmit={submit} className="stack">
        {creating && <label>Your name<input value={name} onChange={e => setName(e.target.value)} required minLength={2} autoComplete="name" /></label>}
        <label>Email address<input type="email" value={email} onChange={e => setEmail(e.target.value)} required autoComplete="email" /></label>
        <label>Password<input type="password" value={password} onChange={e => setPassword(e.target.value)}
          required minLength={creating ? 12 : 1} autoComplete={creating ? "new-password" : "current-password"} /></label>
        {creating ? <p className="hint">Use at least 12 characters.</p>
          : <Link className="text-link" href="/auth/forgot-password">Forgot your password?</Link>}
        {error && !anyProvider && <p className="error" role="alert">{error}</p>}
        <button className="button button-primary" disabled={busy}>{busy ? "Please wait…" : creating ? "Create account" : "Sign in"}</button>
      </form>

      <p className="auth-switch">{creating ? "Already have an account?" : "New to DevHive?"}{" "}
        <button type="button" className="text-button" onClick={() => { setMode(creating ? "login" : "register"); setError(""); }}>
          {creating ? "Sign in" : "Create an account"}</button></p>
    </div></section>
  </main>;
}
