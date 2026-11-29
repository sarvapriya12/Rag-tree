"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { useApp } from "@/lib/app";
import { useNotify } from "@/lib/notify";
import SignInMethods from "@/components/account/SignInMethods";
import AiKeys from "@/components/account/AiKeys";
import Appearance from "@/components/account/Appearance";

/** Sign out of this browser. It asks first and says what stays. */
function SignOut() {
  const { signOut } = useApp();
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const keepRef = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (confirming) keepRef.current?.focus(); }, [confirming]);

  function keep() {
    setConfirming(false);
    window.setTimeout(() => document.getElementById("sign-out-button")?.focus(), 0);
  }
  return <section className="panel" aria-labelledby="sign-out-title">
    <h2 id="sign-out-title">Sign out</h2>
    <p className="muted">Signing out here does not sign out your other browsers.</p>
    <button id="sign-out-button" type="button" className="button button-secondary" aria-expanded={confirming}
      disabled={busy} onClick={() => setConfirming(true)}>Sign out of this browser</button>
    {confirming && <div className="confirm" role="group" aria-labelledby="confirm-sign-out">
      <p id="confirm-sign-out"><strong>Sign out of this browser?</strong> You will need to sign in again here. Other browsers stay signed in. Your workspaces and notes stay.</p>
      <div className="confirm__actions">
        <button ref={keepRef} type="button" className="button button-secondary" onClick={keep}>Stay signed in</button>
        <button type="button" className="button button-danger" disabled={busy}
          onClick={() => { setBusy(true); void signOut(); }}>{busy ? "Signing out…" : "Sign out"}</button>
      </div>
    </div>}
  </section>;
}

/** Everything about the person, independent of any workspace: how they sign in, their own AI keys, appearance, sign out.
 *  The page heading comes from PageFrame. The sections are in the order people need them. */
export default function AccountPage() {
  const { refreshUser } = useApp();
  const notify = useNotify();
  const router = useRouter();
  const params = useSearchParams();
  const [handled, setHandled] = useState(false);
  const [secured, setSecured] = useState(false);

  // The GitHub and Google return trips land here with a result in the address; show it once, then tidy the address.
  useEffect(() => {
    if (handled) return;
    const connected = params.get("github") === "connected";
    const problem = params.get("github_error");
    const wasSecured = params.get("secured") === "1";
    if (params.get("account") === "linked") notify.ok("Account linked.");
    if (connected) { notify.ok("GitHub connected. Your repositories are ready to choose."); void refreshUser(); }
    if (problem) notify.error(params.get("github_message") ?? `GitHub connection failed: ${problem.replaceAll("_", " ")}`);
    if (wasSecured) setSecured(true);
    if (connected || problem || wasSecured || params.get("account")) router.replace("/account");
    setHandled(true);
  }, [params, handled, notify, refreshUser, router]);

  return <div className="account-page">
    {/* A live region that is always on the page, so the notice is announced when it appears. */}
    <div role="status">
      {secured && <section className="panel account-secured" aria-label="Your account was secured">
        <p><strong>We secured this account.</strong> Because its email address had not been confirmed before, we signed out other sessions and
          removed the earlier password, connections and personal AI keys. Your workspaces and notes are unchanged. Set a password below if you want one.</p>
      </section>}
    </div>
    <SignInMethods onChanged={() => void refreshUser()} />
    <AiKeys />
    <Appearance />
    <SignOut />
  </div>;
}
