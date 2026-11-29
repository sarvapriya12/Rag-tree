"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { startGitHubOAuth } from "@/lib/github-oauth";
import { startSupabaseSignIn } from "@/lib/supabase-browser";
import { GitHubMark, GoogleMark, KeyMark } from "@/components/common/ProviderIcons";

type Connections = {
  name: string; email: string;
  password: { set: boolean };
  github: { available: boolean; sign_in: boolean; repository_access: boolean; login: string | null;
    can_disconnect: boolean; manage_url: string };
  google: { available: boolean; linked: boolean; can_disconnect: boolean };
};
type Disconnected = { disconnected: boolean; revoked?: boolean | null; manage_url?: string };

function State({ on, children }: { on: boolean; children: React.ReactNode }) {
  return <span className={on ? "state-on" : "state-off"}>{children}</span>;
}

/** How this person signs in and which accounts DevHive is connected to, with a safe way to disconnect each.
 *  The last way in can never be removed: its button stays on the page, says it is unavailable, and the reason is next to it. */
export default function SignInMethods({ onChanged }: { onChanged: () => void }) {
  const [info, setInfo] = useState<Connections | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [confirm, setConfirm] = useState<"github" | "google" | null>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);

  const load = useCallback(async () => {
    try { setInfo(await api<Connections>("/auth/connections")); }
    catch (problem) { setError(problem instanceof Error ? problem.message : "Could not load your accounts"); }
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (confirm) cancelRef.current?.focus(); }, [confirm]);

  async function run(name: string, task: () => Promise<void>) {
    setBusy(name); setError(""); setNotice("");
    try { await task(); }
    catch (problem) { setError(problem instanceof Error ? problem.message : "Something went wrong"); }
    finally { setBusy(""); }
  }

  const connectGithub = () => run("github", () => startGitHubOAuth("connect"));
  const linkGoogle = () => run("google", () => startSupabaseSignIn("google", true));

  // Closing the question puts focus back on the button that opened it.
  function closeConfirm(provider: "github" | "google") {
    setConfirm(null);
    window.setTimeout(() => document.getElementById(`disconnect-${provider}`)?.focus(), 0);
  }

  const disconnect = (provider: "github" | "google") => run(provider, async () => {
    const result = await api<Disconnected>(`/auth/connections/${provider}`, "DELETE");
    setConfirm(null);
    const message = provider === "google" ? "Google disconnected."
      : result.revoked === true ? "GitHub disconnected. DevHive's access was also revoked on GitHub."
      : result.revoked === false ? "GitHub disconnected from DevHive, but GitHub could not be reached to revoke the grant. Remove DevHive under your GitHub authorized apps to finish."
      : "GitHub disconnected.";
    await load(); onChanged();
    setNotice(message); // after the rows have refreshed, so the page never says "disconnected" beside "granted"
  });

  if (!info) return <section className="panel" aria-labelledby="account-title" aria-busy={!error}>
    <h2 id="account-title">How you sign in</h2>
    <p className={error ? "error" : "muted"} role={error ? "alert" : "status"}>{error || "Loading your accounts…"}</p>
  </section>;
  const { github, google, password } = info;
  const githubConnected = github.sign_in || github.repository_access;

  return <section className="panel" aria-labelledby="account-title">
    <h2 id="account-title">How you sign in</h2>
    <p className="muted">Signed in as <strong>{info.name}</strong> ({info.email}). Sign in and repository access both go through the accounts below, so you never share a password with DevHive.</p>
    {error && <p className="message message-error" role="alert">{error}</p>}
    {notice && <p className="message message-success" role="status">{notice}</p>}

    <ul className="account-list">
      <li className="account-row">
        <div className="account-row__main">
          <GitHubMark className="account-row__mark" />
          <div>
            <h3>GitHub</h3>
            <p>Sign in with GitHub and let DevHive read your repositories, including private ones.</p>
            <dl>
              <div><dt>Sign in:</dt><dd><State on={github.sign_in}>{github.sign_in ? "Linked" : "Not linked"}</State></dd></div>
              <div><dt>Repository access:</dt><dd><State on={github.repository_access}>{github.repository_access
                ? `Granted${github.login ? ` as @${github.login}` : ""}` : "Not granted"}</State></dd></div>
            </dl>
            {!github.available && <p className="hint">GitHub is not set up on this server yet, so it cannot be connected here.</p>}
            {githubConnected && !github.can_disconnect && <p id="why-github" className="hint">GitHub is your only way to sign in, so it cannot be disconnected.{" "}
              <Link className="text-link" href="/auth/forgot-password">Set a password</Link>{google.available ? " or link Google" : ""} first, then you can disconnect it.</p>}
          </div>
        </div>
        <div className="account-row__actions">
          {github.available && <button className={`button ${github.repository_access ? "button-secondary" : "button-primary"}`}
            disabled={busy !== ""} onClick={connectGithub}>{busy === "github" ? "Opening GitHub…" : github.repository_access ? "Reconnect" : github.sign_in ? "Allow repository access" : "Connect GitHub"}</button>}
          {githubConnected && <button id="disconnect-github" className="button button-danger" disabled={busy !== ""}
            aria-disabled={!github.can_disconnect} aria-describedby={github.can_disconnect ? undefined : "why-github"}
            aria-expanded={confirm === "github"} onClick={() => { if (github.can_disconnect) setConfirm("github"); }}>Disconnect</button>}
        </div>
      </li>
      {confirm === "github" && <li className="confirm"><div role="group" aria-labelledby="confirm-github">
        <p id="confirm-github"><strong>Disconnect GitHub?</strong> DevHive will revoke its access on GitHub and delete the stored token. You will not be able to open private repositories or sign in with GitHub until you connect again. Your workspaces and notes stay.</p>
        <div className="confirm__actions">
          <button ref={cancelRef} className="button button-secondary" onClick={() => closeConfirm("github")}>Keep connected</button>
          <button className="button button-danger" disabled={busy !== ""} onClick={() => disconnect("github")}>{busy === "github" ? "Disconnecting…" : "Disconnect GitHub"}</button>
        </div></div>
      </li>}

      <li className="account-row">
        <div className="account-row__main">
          <GoogleMark className="account-row__mark" />
          <div>
            <h3>Google</h3>
            <p>Sign in with your Google account.</p>
            <dl><div><dt>Sign in:</dt><dd><State on={google.linked}>{google.linked ? "Linked" : "Not linked"}</State></dd></div></dl>
            {!google.available && <p className="hint">Google sign-in is not set up on this server.</p>}
            {google.linked && !google.can_disconnect && <p id="why-google" className="hint">Google is your only way to sign in, so it cannot be disconnected. Link GitHub or{" "}
              <Link className="text-link" href="/auth/forgot-password">set a password</Link> first.</p>}
          </div>
        </div>
        <div className="account-row__actions">
          {google.available && !google.linked && <button className="button button-secondary" disabled={busy !== ""} onClick={linkGoogle}>Link Google</button>}
          {google.linked && <button id="disconnect-google" className="button button-danger" disabled={busy !== ""}
            aria-disabled={!google.can_disconnect} aria-describedby={google.can_disconnect ? undefined : "why-google"}
            aria-expanded={confirm === "google"} onClick={() => { if (google.can_disconnect) setConfirm("google"); }}>Disconnect</button>}
        </div>
      </li>
      {confirm === "google" && <li className="confirm"><div role="group" aria-labelledby="confirm-google">
        <p id="confirm-google"><strong>Disconnect Google?</strong> You will no longer be able to sign in with Google. Your workspaces and notes stay.</p>
        <div className="confirm__actions">
          <button ref={cancelRef} className="button button-secondary" onClick={() => closeConfirm("google")}>Keep linked</button>
          <button className="button button-danger" disabled={busy !== ""} onClick={() => disconnect("google")}>{busy === "google" ? "Disconnecting…" : "Disconnect Google"}</button>
        </div></div>
      </li>}

      <li className="account-row">
        <div className="account-row__main">
          <KeyMark className="account-row__mark" />
          <div>
            <h3>Password</h3>
            <p>{password.set ? "You can sign in with your email and password." : "You have no password. Set one by email if you want a way in that does not depend on GitHub or Google."}</p>
            <dl><div><dt>Status:</dt><dd><State on={password.set}>{password.set ? "Set" : "Not set"}</State></dd></div></dl>
          </div>
        </div>
        <div className="account-row__actions">
          <Link className="button button-secondary" href="/auth/forgot-password">{password.set ? "Change by email" : "Set a password"}</Link>
        </div>
      </li>
    </ul>
    {githubConnected && <p className="hint">Prefer to check yourself? You can review or remove DevHive any time on <a href={github.manage_url} target="_blank" rel="noreferrer">GitHub&apos;s authorized apps page<span className="sr-only"> (opens in a new tab)</span></a>.</p>}
  </section>;
}
