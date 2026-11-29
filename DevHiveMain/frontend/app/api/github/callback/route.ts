import { timingSafeEqual } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import { backendFetch, publicOrigin } from "@/lib/backend";
import { createBrowserSession, getBrowserSession } from "@/lib/session";

const COOKIES = ["devhive_github_state", "devhive_github_verifier", "devhive_github_purpose", "devhive_github_user"];

function equal(a: string, b: string) {
  const left = Buffer.from(a);
  const right = Buffer.from(b);
  return left.length === right.length && timingSafeEqual(left, right);
}

// GitHub redirects here after the person approves (or cancels). The code is redeemed by the backend,
// which holds the client secret, so no access token ever reaches the browser or this server.
export async function GET(request: NextRequest) {
  const origin = publicOrigin(request);
  const purpose = request.cookies.get("devhive_github_purpose")?.value === "connect" ? "connect" : "login";

  function leave(path: string, params: Record<string, string>) {
    const destination = new URL(path, origin);
    for (const [key, value] of Object.entries(params)) destination.searchParams.set(key, value.slice(0, 200));
    const redirect = NextResponse.redirect(destination);
    for (const name of COOKIES) redirect.cookies.set(name, "", { path: "/api/github", maxAge: 0 });
    return redirect;
  }
  const fail = (reason: string, message?: string) => purpose === "login"
    ? leave("/login", { error: message ?? "GitHub sign-in failed. Please try again." })
    : leave("/", { github_error: reason, ...(message ? { github_message: message } : {}) });

  const params = request.nextUrl.searchParams;
  if (params.get("error")) {
    return params.get("error") === "access_denied"
      ? fail("cancelled", "You cancelled the GitHub authorization.") : fail("authorization_failed");
  }
  const state = params.get("state") ?? "";
  const code = params.get("code") ?? "";
  const saved = request.cookies.get("devhive_github_state")?.value ?? "";
  const verifier = request.cookies.get("devhive_github_verifier")?.value ?? "";
  if (!state || !saved || !equal(state, saved) || !code || !verifier) return fail("authorization_failed");

  const redirectUrl = process.env.GITHUB_OAUTH_REDIRECT_URL || `${origin}/api/github/callback`;
  if (new URL(redirectUrl).origin !== origin) return fail("configuration");
  const payload = JSON.stringify({ code, code_verifier: verifier, redirect_uri: redirectUrl });
  const json = { "Content-Type": "application/json" };

  try {
    if (purpose === "login") {
      const response = await backendFetch("/auth/github/signin", { method: "POST", headers: json, body: payload });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) return fail("sign_in_failed", typeof data.detail === "string" ? data.detail : undefined);
      await createBrowserSession(data.user.id, data.token, data.expires_at);
      // A first verified sign-in can secure an account whose email was never confirmed: Account explains it, once.
      return data.account_secured === true ? leave("/account", { secured: "1" }) : leave("/", {});
    }
    const session = await getBrowserSession();
    const userId = request.cookies.get("devhive_github_user")?.value ?? "";
    if (!session || session.backendUserId !== userId) return fail("authorization_failed");
    const response = await backendFetch("/auth/github/connect", { method: "POST", body: payload,
      headers: { ...json, Authorization: `Bearer ${session.token}` } });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) return fail("connection_failed", typeof data.detail === "string" ? data.detail : undefined);
    return leave("/", { github: "connected" });
  } catch {
    return fail("connection_failed");
  }
}
